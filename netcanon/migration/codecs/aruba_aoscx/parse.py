"""
Parse path for Aruba AOS-CX (``show running-config`` form).

Public functions: :func:`parse_intent` — raw text in,
:class:`CanonicalIntent` out, for the AOS-CX switch portfolio (6000 /
6100 / 6200 / 6300 / 6400 / 8100 / 8320 / 8325 / 8360 / 8400 / 9300 /
CX-10000) on AOS-CX 10.x; and :func:`without_banner_bodies` — the text
with every line of each banner emptied, which every reader of the parse
is given (the codec's Tier-3 rows among them; the probe reads the text
as it came).

Note: probe is in :mod:`.codec`; this module assumes input has already
been classified as Aruba AOS-CX CLI text.

Surface (Phase 1 = Tier-1; Phase 2 adds the L2 + LAG + users surface):

* ``hostname <name>`` → :attr:`CanonicalIntent.hostname`.
* ``!Version ArubaOS-CX <ver>`` → :attr:`CanonicalIntent.source_version`
  (echoed on same-vendor render, #297; a fresh banner otherwise).
* ``vlan <id>`` stanzas (one id per line) + nested ``name`` / ``description``
  → :class:`CanonicalVlan`, plus SVI synthesis from ``interface vlan N``.
* ``vrf <name>`` (top-level) → :class:`CanonicalRoutingInstance`, with
  the stanza's ``rd <value>`` and ``route-target import|export|both
  <value> evpn`` lines (HPE, *AOS-CX 10.06 VXLAN EVPN Guide*: the
  ``route-target {evpn}`` command, context ``config-vrf``, and the
  printed configuration of its symmetric IRB example).  Any other
  line of the stanza is counted in a ``vrf:`` row.
* ``interface <name>`` blocks → :class:`CanonicalInterface` carrying
  ``description`` / admin-state (``no shutdown`` / ``shutdown``) / ``mtu``
  / ``ip address X/N`` (CIDR) / ``ipv6 address X/N`` / ``vrf attach <name>``
  and (Phase 2) the L2 switchport surface — ``no routing`` + ``vlan
  access <N>`` / ``vlan trunk native <N> [tag]`` / ``vlan trunk allowed
  <list|all>`` — plus LAG membership (``lag <N>``).
* ``interface lag <N> [multi-chassis]`` stanzas → :class:`CanonicalLAG`
  (Phase 2; ``lacp mode active|passive`` → mode, absent → static) AND a
  :class:`CanonicalInterface` (kind ``lag``) carrying the LAG's switchport
  state.  The ``multi-chassis`` (VSX MLAG) modifier is dropped in v1.
* a sub-interface of a port or a LAG (``interface 1/1/1.201``,
  ``interface lag 1.201``) → a :class:`CanonicalInterface` whose
  ``dot1q_vlan`` is the tag its ``encapsulation dot1q <VLAN-ID>``
  states, read whole (:func:`_tag_read`).
* the management port (``interface mgmt``) is in a VRF ``mgmt`` that no
  line states, and its ``default-gateway`` is that VRF's default route;
  both are inferred (:mod:`.management_vrf` says from what).
* ``user <name> group <group> password <ciphertext|plaintext> <value>``
  (Phase 2) → :class:`CanonicalLocalUser` (``group`` → role;
  administrators → priv 15, else 1; the keyword, not the value's shape,
  says which kind of secret it is).
* top-level ``ip route <dest>/<prefix> <gw> [<dist>] [vrf <name>]``
  → :class:`CanonicalStaticRoute`, its VRF from ``vrf <name>`` and its
  distance from a bare number or ``distance <n>`` (:func:`_route_tail`).
  A route that discards (``nullroute``, ``reject`` where the next hop
  goes), a route that states no next hop, and a route line that is not
  read are left out, and one row a kind counts them
  (:func:`_routes_not_held_rows`).

Where this codec diverges from ``cisco_nxos`` (its closest template) —
see ``docs/fixture-research-2015/11-aruba_aoscx.md``:

* **Interface names are multi-token**: ``interface 1/1/1`` (member /
  slot / port triple), ``interface vlan 11``, ``interface lag 1``,
  ``interface loopback 0``, ``interface mgmt``.  The canonical ``name``
  carries the space; :mod:`.port_names` splits it back.
* **Default admin-state is DOWN** for physical / mgmt / LAG / VXLAN
  interfaces (an enabled one carries an explicit ``no shutdown``); a
  loopback and a VLAN interface (``interface vlan N``) are up unless
  they say ``shutdown``.  The scratch default is therefore type-aware.
* **L2 is opt-in**: AOS-CX ports default to routed (L3); ``no routing``
  marks a port L2, with ``vlan access`` / ``vlan trunk`` carrying the
  membership — the INVERSE of NX-OS (which defaults L2 and uses ``no
  switchport`` for routed).
* VRF stanza keyword is bare ``vrf <name>``; per-interface bind is ``vrf
  attach <name>``.

* ``interface vxlan <N>`` VTEP (Phase 4) → :class:`CanonicalVxlan`
  L2 VLAN↔VNI bindings (``vni <VNI>`` / nested ``vlan <VLAN>``) + the
  switch-level ``source ip`` (an IPv4 address, in ``source_address``;
  ``source_interface`` names the one interface whose first address it
  is, or nothing).  A VTEP that is down (it says
  ``shutdown``, or no ``no shutdown``) carries none of its VNIs: it
  is left out, with them, and said in a ``shutdown:`` row.  A
  ``vtep-peer <address>`` line under a ``vni`` is a static peer of
  that VNI, in its ``flood_list``; one under a VNI that binds no
  VLAN is counted in an ``interface vxlan:`` row.
* An L3 VNI (``vni <VNI>`` / ``routing`` / ``vrf <name>``, the same
  guide's ``routing`` and ``vrf`` commands, context ``config-vni``)
  → :attr:`CanonicalRoutingInstance.l3_vni` of that VRF.  An L3 VNI
  of the default VRF (``routing`` and no ``vrf``), a VNI that names
  a VRF and says no ``routing``, a VNI that holds a VLAN and routing,
  and any other line of the VTEP are counted in an ``interface
  vxlan:`` row.
* The domain, the DNS resolvers and the NTP servers of the ``default``
  VRF (``ip dns domain-name``, ``ip dns server-address``, ``ntp
  server`` with ``ntp enable``): :mod:`.management_plane`, which says
  what is left out and why.

Deferred to later phases (parse-and-ignore in v1): the per-VLAN L2VNI
RD / route-target (``evpn / vlan N / rd auto / route-target ...`` —
almost always ``auto``-derived, no cross-vendor canonical home), VSX
(incl. the LAG
``multi-chassis`` flag), and the Tier-3 protocol / ACL / QoS blocks.
A line in column 0 that none of these readers takes is a row of
``dropped_tier3_sections`` (:func:`_rows_for_what_no_reader_takes`):
``evpn``, ``vsx``, ``ssh server``, ``spanning-tree``, ``apply
access-list``, ``logging``, a second ``hostname``.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import islice

from ..._bonds import HASH_NOT_READ
from ..._tier3_detection import (
    is_an_aoscx_section_line,
    left_out_rows,
    row_that_holds_the_job,
    unread_top_level_rows,
)
from ..._user_secrets import classify_hash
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
    CanonicalVxlan,
)
from ...limits import charge, ticked
from .._address_lines import AddressLines
from .._helpers import (
    RESTRICTED,
    Communities,
    TrunksByName,
    Uniques,
    UpOrDown,
    _is_link_local_v6,
    _normalise_mac_to_colon_hex,
    _parse_vlan_list,
    a_few_named,
    a_tag,
    address_key,
    held_by,
    ip_mtu_read,
    keyword_stanza_rows,
    vlan_id_run,
    vtep_source_by_its_address,
    without_keyword_or_range_stanzas,
    without_unread_tags,
)
from .._input_shape import detect_input_shape
from .._one_interface import one_interface, rows_of_headers
from .._scanner import Body, _lines, first_flat_stanza, scan_stanzas, without_text_bodies
from .._server_groups import rows_of_server_groups
from .._snmp_reach import ANSWERED_IN_V3_ONLY
from .._vlan_stanzas import VLAN_LIST_RE, VlanStanzas
from ..base import ParseError
from . import port_names as _port_names
from .management_plane import DEFAULT_VRF, read_management_plane
from .management_vrf import give_the_management_vrf, read_the_gateway

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Regex constants — module-level so they compile once per import.
# ---------------------------------------------------------------------------

#: The patterns applied to the whole text under ``re.MULTILINE`` read
#: one line each: the white space between their words is ``[^\S\n]``,
#: never ``\s``, which crosses a line break -- ``snmp-server
#: system-location`` with no value was read with the NEXT line for its
#: location, and that line was in no row
#: (:func:`_rows_for_what_no_reader_takes` asks a line at a time).
_HOSTNAME_RE = re.compile(r"^hostname[^\S\n]+(\S+)", re.IGNORECASE | re.MULTILINE)
#: ``user-group <name>`` in column 0: a user group the config defines.
#: Names only: the stanza is a Tier-3 row as before, and what the
#: role grants is not read (``CanonicalIntent.roles_defined``).
_USER_GROUP_RE = re.compile(r"^user-group[^\S\n]+(\S+)", re.MULTILINE)
#: ``!Version ArubaOS-CX FL.10.13.1000`` — the platform-family-prefixed
#: release string after the ``ArubaOS-CX`` marker.
_VERSION_RE = re.compile(
    r"^!Version[^\S\n]+ArubaOS-CX[^\S\n]+(\S+)", re.IGNORECASE | re.MULTILINE,
)

#: ``interface <name>`` — captures the type token plus an OPTIONAL
#: space-separated numeric index, so ``interface vlan 11`` -> ``vlan 11``,
#: ``interface lag 1 multi-chassis`` -> ``lag 1`` (modifier dropped),
#: ``interface lag 1.201`` -> ``lag 1.201`` (a LAG's sub-interface: read
#: as ``lag 1`` it was a second record of the LAG, the sub-interface's
#: address on the LAG), and ``interface 1/1/1`` -> ``1/1/1`` (the triple
#: is one ``\S+`` token).
_IFACE_RE = re.compile(r"^interface\s+(\S+)(?:\s+(\d+(?:\.\d+)?))?\b", re.IGNORECASE)
#: The name of a LAG itself, ``lag <N>`` -- not of its sub-interface.
_A_LAG_NAME_RE = re.compile(r"lag\s+\d+", re.IGNORECASE)
_DESC_RE = re.compile(r"^\s+description\s+(.+)", re.IGNORECASE)
_SHUTDOWN_RE = re.compile(r"^\s+shutdown\s*$", re.IGNORECASE)
_NO_SHUTDOWN_RE = re.compile(r"^\s+no\s+shutdown\s*$", re.IGNORECASE)
#: ``mtu 9198`` — the largest Ethernet payload (HPE's VSG: "the same
#: bytes as the Layer 3 MTU").
_MTU_RE = re.compile(r"^\s+mtu\s+(\d+)\s*$", re.IGNORECASE)
#: ``ip mtu 9198`` — the largest IP packet, a setting of its own whose
#: default is 1500 whatever ``mtu`` says
#: (``IP_MTU_THAT_IS_NOT_STATED`` in ``codecs/_helpers.py``).
_IP_MTU_RE = re.compile(r"^\s+ip\s+mtu\s+(\d+)\s*$", re.IGNORECASE)
#: ``ip address 10.0.0.1/24`` — CIDR form, never dotted mask.  The mgmt
#: port's ``ip static`` form is read by ``_MGMT_STATIC_RE`` and its
#: ``ip dhcp`` by ``_IP_DHCP_RE``.
_IP_CIDR_RE = re.compile(
    r"^\s+ip\s+address\s+(\d+\.\d+\.\d+\.\d+)/(\d{1,3})(?!\S)",
    re.IGNORECASE,
)
#: ``ipv6 address 2001:db8::1/64`` — CIDR form.  What is after it is
#: read by its words (:func:`_on_an_address_line`): up to 0.9.0 an
#: address with ``tag <n>`` after it was not read at all.
_IPV6_CIDR_RE = re.compile(
    r"^[^\S\n]+ipv6[^\S\n]+address[^\S\n]+([^\s/]+)/(\d{1,3})(?!\S)",
    re.IGNORECASE,
)
#: ``ipv6 address link-local fe80::1/64``: AOS-CX has the keyword ahead
#: of the address (HPE's IP Services Guide, 10.07 to 10.16).  With no
#: address the switch makes one, and there is none to read.  Up to
#: 0.8.2 the line was not read.
_IPV6_LINK_LOCAL_RE = re.compile(
    r"^[^\S\n]+ipv6[^\S\n]+address[^\S\n]+link-local[^\S\n]+"
    r"([0-9A-Fa-f]+:[0-9A-Fa-f:.]*)/(\d{1,3})[^\S\n]*$",
    re.IGNORECASE,
)
#: ``vrf attach <name>`` inside an interface stanza (AOS-CX form of
#: NX-OS's ``vrf member`` / IOS-XE's ``vrf forwarding``).
_VRF_ATTACH_RE = re.compile(r"^\s+vrf\s+attach\s+(\S+)\s*$", re.IGNORECASE)

# ── L2 switchport grammar (Phase 2) ──
# AOS-CX ports default to routed (L3); ``no routing`` marks a port L2 and
# the ``vlan access`` / ``vlan trunk`` lines carry the membership.  Mode
# is set by the vlan lines (mirrors the arista/NX-OS render-decides model,
# inverted): a port carrying an IP keeps ``switchport_mode=None`` (routed).
_NO_ROUTING_RE = re.compile(r"^\s+no\s+routing\s*$", re.IGNORECASE)
_VLAN_ACCESS_RE = re.compile(r"^\s+vlan\s+access\s+(\d+)\s*$", re.IGNORECASE)
#: ``vlan trunk native <N> [tag]``.  With ``tag`` the native VLAN is
#: sent tagged and untagged frames are dropped (BPDUs aside): the trunk
#: carries no VLAN untagged, and is read as having no native VLAN.
_VLAN_TRUNK_NATIVE_RE = re.compile(
    r"^\s+vlan\s+trunk\s+native\s+(\d+)(\s+tag)?\s*$", re.IGNORECASE,
)
#: ``vlan trunk allowed <list|all>`` — ``all`` is every id, 1-4094
#: (the render writes ``all`` for that list and for no other).
# Anchor the value on a leading ``\S`` and let the consumer ``.strip()`` the
# trailing whitespace, instead of ``(.+?)\s*$`` -- the lazy ``.+?`` overlapped
# both the leading ``\s+`` separator and the trailing ``\s*`` (polynomial
# ReDoS, CodeQL py/polynomial-redos #125).  Every real trunk line has a VLAN
# list or ``all``; a value-less ``vlan trunk allowed`` was degenerate config
# (it gave an empty list, which was then read as "all") and is now skipped.
_VLAN_TRUNK_ALLOWED_RE = re.compile(
    r"^\s+vlan\s+trunk\s+allowed\s+(\S.*)$", re.IGNORECASE,
)
#: ``lag <N>`` on a physical port declares it a member of ``lag <N>``.
_LAG_MEMBER_RE = re.compile(r"^\s+lag\s+(\d+)\s*$", re.IGNORECASE)
#: ``lacp mode active|passive`` inside an ``interface lag N`` stanza.
_LACP_MODE_RE = re.compile(
    r"^\s+lacp\s+mode\s+(active|passive)\s*$", re.IGNORECASE,
)

#: ``user <name> group <group> password <ciphertext|plaintext> <value>``
#: (Phase 2).  The value is a single token (a ciphertext is base64-ish, no
#: spaces).  The keyword is CAPTURED: it says what the value is
#: (:func:`_stored_secret`).
_USER_RE = re.compile(
    r"^user[^\S\n]+(\S+)[^\S\n]+group[^\S\n]+(\S+)[^\S\n]+password"
    r"[^\S\n]+(ciphertext|plaintext)[^\S\n]+(\S+)",
    re.IGNORECASE | re.MULTILINE,
)
#: AOS-CX built-in group that maps to the cross-vendor admin privilege.
_AOSCX_ADMIN_GROUPS = {"administrators"}

# ── SNMP (Phase 2b) ──
# AOS-CX uses `system-location` / `system-contact` (not `location` /
# `contact`), `snmp-server community <name>`, and a `snmpv3 user` block
# whose auth / priv keys are `<ciphertext|plaintext> <blob>`.
#
# ``snmp-server community <name>`` opens the community's context, whose
# lines say its access (``access-level {ro | rw}``, read-only where none
# is given), its MIB view (``view``) and its ACL (``access-list``).
_SNMP_COMMUNITY_RE = re.compile(
    r"^snmp-server[^\S\n]+community[^\S\n]+(\S+)([^\n]*)",
    re.IGNORECASE | re.MULTILINE,
)
#: The line of a community's context that says its access, and nothing
#: else; any other line of the context restricts the community.
_COMMUNITY_ACCESS_RE = re.compile(r"^[^\S\n]+access-level[^\S\n]+(ro|rw)[^\S\n]*$")
_SNMP_LOCATION_RE = re.compile(
    r"^snmp-server[^\S\n]+system-location[^\S\n]+(.+)$",
    re.IGNORECASE | re.MULTILINE,
)
_SNMP_CONTACT_RE = re.compile(
    r"^snmp-server[^\S\n]+system-contact[^\S\n]+(.+)$",
    re.IGNORECASE | re.MULTILINE,
)
#: ``snmpv3 user <name> auth <proto> auth-pass <ciphertext|plaintext>
#: <blob> [priv <proto> priv-pass <ciphertext|plaintext> <blob>]``.  The
#: blob is device-key-encrypted (preserved verbatim; lossy cross-vendor /
#: cross-device).  The ``ciphertext`` / ``plaintext`` keyword is CAPTURED:
#: it is the switch's own statement of what the value is, and each token
#: carries its own, so auth and priv are read independently.  The line
#: ends with the user's ``access-level ro|rw`` where it names one (HPE,
#: AOS-CX SNMP/MIB Guide of 10.13 and 10.16, ``snmpv3 user``: the
#: syntax and the guide's example put it last on the line).
_SNMPV3_USER_RE = re.compile(
    r"^snmpv3[^\S\n]+user[^\S\n]+(\S+)"
    r"[^\S\n]+auth[^\S\n]+(\S+)[^\S\n]+auth-pass[^\S\n]+(ciphertext|plaintext)"
    r"[^\S\n]+(\S+)"
    r"(?:[^\S\n]+priv[^\S\n]+(\S+)[^\S\n]+priv-pass[^\S\n]+(ciphertext|plaintext)"
    r"[^\S\n]+(\S+))?"
    r"(?:[^\S\n]+access-level[^\S\n]+(ro|rw)(?!\S))?",
    re.IGNORECASE | re.MULTILINE,
)
#: ``snmpv3 user <name> view <view>``: the MIB view a user reads, which
#: narrows what it may reach (the same guides, from 10.10).  The line
#: itself is not translated, and stays a row of what no reader takes.
_SNMPV3_USER_VIEW_RE = re.compile(
    r"^snmpv3[^\S\n]+user[^\S\n]+(\S+)[^\S\n]+view[^\S\n]+\S",
    re.IGNORECASE | re.MULTILINE,
)
#: What the source's group grants a user, for each ``access-level``
#: (``group_access``): ``ro`` reads, ``rw`` reads and writes, and a
#: user with no view reads every object.  A line that names no level
#: states no grant: no guide says which a user has by default.
_V3_GRANT_OF_LEVEL = {"ro": "read", "rw": "read-write"}
#: ``snmp-server vrf <name>``: a VRF the SNMP agent is enabled on.
#: SNMP is enabled on no VRF until such a line names one (HPE, AOS-CX
#: SNMP/MIB Guide of 10.13, "Configuring SNMP", and the AOS-CX 10.01
#: command reference, ``snmp-server vrf``, as their text is indexed:
#: the pages refuse an automated read).  ``default`` is the global
#: table (:func:`_parse_snmp`).
_SNMP_VRF_RE = re.compile(
    r"^snmp-server[^\S\n]+vrf[^\S\n]+(\S+)[^\S\n]*$",
    re.IGNORECASE | re.MULTILINE,
)


def _enables_snmp_on_the_default_vrf(line: str) -> bool:
    """Whether *line* is ``snmp-server vrf default``, which the parse
    reads (:func:`_parse_snmp`).  A line that names another VRF is a
    row: the tree holds no agent's VRF."""
    m = _SNMP_VRF_RE.match(line)
    return m is not None and m.group(1) == DEFAULT_VRF


#: ``[no] snmp-server snmpv3-only``: the switch accepts SNMPv3 messages
#: only, and SNMPv1 and SNMPv2c are off (HPE, AOS-CX SNMP/MIB Guide of
#: 10.15, ``snmp-server snmpv3-only``, as its text is indexed; a command
#: of 10.10 and later).
_SNMP_V3_ONLY_RE = re.compile(
    r"^(no[^\S\n]+)?snmp-server[^\S\n]+snmpv3-only[^\S\n]*$",
    re.IGNORECASE | re.MULTILINE,
)


def _accepts_v3_only(raw: str) -> bool:
    """Whether *raw* has the switch accept SNMPv3 messages only: the last
    :data:`_SNMP_V3_ONLY_RE` line decides."""
    only = False
    for m in ticked(_SNMP_V3_ONLY_RE.finditer(raw)):
        only = m.group(1) is None
    return only


def _snmp_vrfs(raw: str) -> set[str]:
    """The VRFs the ``snmp-server vrf`` lines of *raw* enable the SNMP
    agent on: none where no line names one."""
    return {m.group(1) for m in ticked(_SNMP_VRF_RE.finditer(raw))}


#: A trap host: ``snmp-server host <address> trap version {v1 | v2c}
#: [community <string>] [port <udp-port>] [vrf <vrf>]``, the same with
#: ``inform version v2c``, and ``snmp-server host <address> {trap |
#: inform} version v3 user <name> [port <udp-port>] [vrf <vrf>]`` (HPE,
#: AOS-CX SNMP/MIB Guide of 10.14 and 10.15, ``snmp-server host``, as
#: their text is indexed: the pages refuse an automated read; a lab
#: guide's running configuration prints ``snmp-server host <address>
#: trap version v3 user <name> vrf mgmt``).  The tree holds neither a
#: host's port nor its VRF, so only a line that ends after its community
#: or its user is read (:func:`_parse_trap_hosts`).
_SNMP_HOST_RE = re.compile(
    r"^snmp-server[^\S\n]+host[^\S\n]+(\S+)[^\S\n]+(trap|inform)"
    r"[^\S\n]+version[^\S\n]+(v1|v2c|v3)[^\S\n]+(community|user)"
    r"[^\S\n]+(\S+)[^\S\n]*$",
    re.IGNORECASE | re.MULTILINE,
)

# ── Active-gateway anycast (Phase 3) ──
# AOS-CX VSX/EVPN distributed gateway, configured PER-SVI (Arista-VARP
# style — the VIP is distinct from the SVI's own `ip address`, unlike
# NX-OS DAG where they coincide).  Maps onto the shared anycast canonical
# surface: `active-gateway ip <vip>` -> virtual_gateway_address on the
# address of the SVI whose network holds it (_gateways_of_v4); the first
# `active-gateway ip mac <mac>` -> CanonicalIntent.anycast_gateway_mac.
_ACTIVE_GW_MAC_RE = re.compile(
    r"^\s+active-gateway\s+ip\s+mac\s+(\S+)\s*$", re.IGNORECASE,
)
#: MULTILINE variant for the intent-level chassis-MAC scan.
_ACTIVE_GW_MAC_TOP_RE = re.compile(
    r"^[^\S\n]+active-gateway[^\S\n]+ip[^\S\n]+mac[^\S\n]+(\S+)[^\S\n]*$",
    re.IGNORECASE | re.MULTILINE,
)
#: ``active-gateway ip <vip>`` — the digit guard means it never matches
#: the ``active-gateway ip mac ...`` line.
_ACTIVE_GW_IP_RE = re.compile(
    r"^\s+active-gateway\s+ip\s+(\d+\.\d+\.\d+\.\d+)\s*$", re.IGNORECASE,
)

# ── What an interface states that no reader takes ──
# Each is in force on the switch and is not translated, so the
# interface is named in a row of ``dropped_tier3_sections``
# (:func:`_not_read_rows`).  Before these were looked for, each was
# lost with nothing said, AOS-CX to AOS-CX included.
#: Any ``vrrp <id>`` line of an interface.  The lines indented below
#: it are the group's, its ``no shutdown`` included.  A group of the
#: form :data:`_VRRP_BLOCK_RE` is read (:func:`_vrrp_body`); a
#: ``vrrp`` line of any other form is a row, with its block.
_VRRP_GROUP_RE = re.compile(r"^[^\S\n]+vrrp[^\S\n]+\d+\b", re.IGNORECASE)
#: A VRRP group's block, as AOS-CX prints one: ``vrrp <VRID>
#: address-family ipv4|ipv6``, the group's statements one level
#: deeper, to ``exit`` (every group of the running-configs in HPE's
#: validated reference design for AOS-CX VRRP, on TL.10.03.0001CP).
_VRRP_BLOCK_RE = re.compile(
    r"^[^\S\n]+vrrp[^\S\n]+(?P<group>[0-9]{1,3})[^\S\n]+"
    r"address-family[^\S\n]+(?P<af>ipv4|ipv6)[^\S\n]*$",
    re.IGNORECASE,
)
#: ``router vrrp enable``: the switch runs VRRP.  A group of a
#: switch that does not state it is left out (:class:`_VrrpRead`).
_ROUTER_VRRP_RE = re.compile(
    r"^router[^\S\n]+vrrp[^\S\n]+enable[^\S\n]*$", re.IGNORECASE | re.MULTILINE,
)
#: The first word of a statement under a VRRP group that is named in
#: a row: a keyword, never a value.
_A_VRRP_KEYWORD_RE = re.compile(r"[a-z][a-z0-9-]{0,31}")
#: A number a VRRP statement gives: ASCII digits, few enough to read.
_A_VRRP_NUMBER_RE = re.compile(r"[0-9]{1,6}")
#: Any ``active-gateway ipv6`` line.  The two forms below are read
#: (:func:`_on_an_ipv6_gateway`); any other, a second address, or an
#: address no global address of the interface holds, is a row.
_ACTIVE_GW_V6_RE = re.compile(
    r"^[^\S\n]+active-gateway[^\S\n]+ipv6\b", re.IGNORECASE,
)
#: ``active-gateway ipv6 mac <mac>``, the MAC of the IPv6 active
#: gateway.  Like the IPv4 one it is taken for the switch's
#: (:func:`_switch_gateway_mac`); one that is not is a row.
_ACTIVE_GW_V6_MAC_RE = re.compile(
    r"^[^\S\n]+active-gateway[^\S\n]+ipv6[^\S\n]+mac[^\S\n]+(\S+)[^\S\n]*$",
    re.IGNORECASE,
)
#: MULTILINE variant for the switch's MAC (:func:`_switch_gateway_mac`).
_ACTIVE_GW_V6_MAC_TOP_RE = re.compile(
    r"^[^\S\n]+active-gateway[^\S\n]+ipv6[^\S\n]+mac[^\S\n]+(\S+)[^\S\n]*$",
    re.IGNORECASE | re.MULTILINE,
)
#: The name an ``interface tunnel <n>`` stanza makes (:func:`_is_a_tunnel`).
_TUNNEL_NAME_RE = re.compile(r"tunnel[^\S\n]*\d", re.IGNORECASE)
#: ``active-gateway ipv6 <vip>``: the word after ``ipv6`` is read as an
#: IPv6 address, or the line is a row.
_ACTIVE_GW_V6_IP_RE = re.compile(
    r"^[^\S\n]+active-gateway[^\S\n]+ipv6[^\S\n]+(\S+)[^\S\n]*$",
    re.IGNORECASE,
)
#: A ``default-gateway`` line.  The management port's is read as the
#: default route of its VRF (:mod:`.management_vrf`); any other is a row.
_MGMT_GATEWAY_RE = re.compile(r"^[^\S\n]+default-gateway\b", re.IGNORECASE)
#: An ``ip static`` line, read only in the form below; any other is a
#: row.
_IP_STATIC_RE = re.compile(r"^[^\S\n]+ip[^\S\n]+static\b", re.IGNORECASE)
#: The management port's address, ``ip static <address>/<length>``
#: under ``interface mgmt``: the form the switch prints (both committed
#: inputs that give the port an address) and the one HPE's hardening
#: guide for AOS-CX 10.x gives, beside ``ip dhcp``.  It is read as the
#: port's address, once.
#: ``ip dhcp``: under ``interface mgmt`` the port takes its address
#: from DHCP (four committed inputs, and HPE's hardening guide for
#: AOS-CX 10.x, beside ``ip static``), and so does a VLAN interface
#: (HPE's IP Services Guide).  Under another interface it is a row.
_IP_DHCP_RE = re.compile(r"^[^\S\n]+(no[^\S\n]+)?ip[^\S\n]+dhcp[^\S\n]*$", re.IGNORECASE)
#: ``ipv6 dhcp``: the DHCPv6 client of a VLAN interface (the same guide,
#: 10.15 and 10.16).
_IPV6_DHCP_RE = re.compile(r"^[^\S\n]+(no[^\S\n]+)?ipv6[^\S\n]+dhcp[^\S\n]*$", re.IGNORECASE)
#: ``hash <headers>`` in an ``interface lag`` stanza: which headers the
#: LAG hashes on, which the tree has no field for (a row).
_LAG_HASH_RE = re.compile(r"^[^\S\n]+hash[^\S\n]+\S", re.IGNORECASE)
_MGMT_STATIC_RE = re.compile(
    r"^[^\S\n]+ip[^\S\n]+static[^\S\n]+([0-9]{1,3}(?:\.[0-9]{1,3}){3})/([0-9]{1,2})[^\S\n]*$",
    re.IGNORECASE,
)
#: Each kind, and what its row says of the interfaces named in it.
_NOT_READ: dict[str, str] = {
    "vrrp": (
        "the VRRP groups of {count} interface(s) ({names}) that are not a "
        "`vrrp <id> address-family ipv4|ipv6` block are not translated"
    ),
    "active-gateway ip": (
        "an IPv4 active gateway of {count} interface(s) ({names}) that no "
        "address of the interface holds, or that a second gateway shares an "
        "address with, is not translated"
    ),
    "active-gateway ipv6": (
        "the IPv6 active gateway of {count} interface(s) ({names}) is not translated"
    ),
    "active-gateway mac": (
        "the active-gateway MAC of {count} interface(s) ({names}) is not the "
        "switch's first and is not translated"
    ),
    "tunnel": (
        "the tunnel mode, source and destination of {count} interface(s) "
        "({names}) are not translated"
    ),
    "ip static": "the `ip static` address of {count} interface(s) ({names}) is not read",
    "ip dhcp": "the DHCP client (`ip dhcp`) of {count} interface(s) ({names}) is not read",
    "default-gateway": (
        "the default gateway of {count} interface(s) ({names}) is not read"
    ),
    # ``hash l2-src-dst|l3-src-dst|l4-src-dst`` in an ``interface lag``
    # stanza (netcanon.migration._bonds).
    "hash": HASH_NOT_READ,
}
#: The kinds whose row holds the job ``partial``: the interface has no
#: address, or no way out of its network, in the output where the switch
#: gives it one.
_LEAVES_NO_ADDRESS = frozenset({"ip static", "ip dhcp", "default-gateway"})
#: How many interfaces a row names; the rest are counted.
_NAMED_IN_A_ROW = 3

# ── VXLAN-EVPN (Phase 4) ──
# AOS-CX models the VTEP as ``interface vxlan 1`` (intercepted + NOT
# materialised as an interface — see :func:`_parse_interfaces`); the
# L2 VLAN↔VNI bindings live inside it as ``vni <VNI>`` sub-blocks each
# carrying a nested ``vlan <VLAN>``::
#
#     interface vxlan 1
#         source ip 192.168.100.1
#         no shutdown
#         vni 11
#             vlan 11
#
# Unlike NX-OS / Arista (whose VTEP source is an interface *name*),
# AOS-CX states the source as an IPv4 *address*; it is kept in
# :attr:`CanonicalVxlan.source_address`, and the interface whose first
# address it is goes in ``source_interface``
# (:func:`~netcanon.migration.codecs._helpers.vtep_source_by_its_address`).
# Up to 0.8.2 the address itself was put in ``source_interface``, and
# EOS, IOS-XE, NX-OS and Junos wrote it where an interface name goes.
# The per-VLAN L2VNI
# RD / route-target (``evpn / vlan N / rd auto / route-target ...``) is
# almost always ``auto`` (derived) and has no cross-vendor canonical
# home — it is parse-and-ignore (declared unsupported).  An L3 VNI
# is a ``vni <N>`` sub-block with ``routing`` and ``vrf <name>`` and
# no ``vlan`` (HPE, AOS-CX 10.06 VXLAN EVPN Guide: ``routing``
# "Enables a layer 3 VNI for EVPN VXLAN distributed L3 gateways with
# symmetric IRB"; ``vrf`` changes its VRF, the default one until
# then).  Up to 0.8.2 it was not read and nothing said so, and the
# VRF's ``rd`` and ``route-target ... evpn`` lines with it.
_VXLAN_SOURCE_IP_RE = re.compile(
    r"^\s+source\s+ip\s+(\d+\.\d+\.\d+\.\d+)\s*$", re.IGNORECASE,
)
#: ``vni <N>`` opens a per-VNI sub-block inside ``interface vxlan``.
_VXLAN_VNI_RE = re.compile(r"^\s+vni\s+(\d+)\s*$", re.IGNORECASE)
#: ``vlan <N>`` nested under a ``vni`` sub-block — the L2 VLAN↔VNI bind.
#: (Indented; the top-level VLAN declaration is matched by
#: :data:`_VLAN_TOP_RE`, which anchors ``vlan`` at column 0.)
_VXLAN_VLAN_MAP_RE = re.compile(r"^\s+vlan\s+(\d+)\s*$", re.IGNORECASE)
#: ``shutdown`` / ``no shutdown``: the VTEP's state where the line is
#: at the depth of the stanza's own lines, not under a ``vni``.
_VXLAN_STATE_RE = re.compile(
    r"^([^\S\n]+)(no[^\S\n]+)?shutdown[^\S\n]*$", re.IGNORECASE,
)
#: ``routing`` / ``no routing`` under a ``vni``: whether it is an L3 VNI.
_VXLAN_ROUTING_RE = re.compile(
    r"^[^\S\n]+(no[^\S\n]+)?routing[^\S\n]*$", re.IGNORECASE,
)
#: ``vrf <name>`` under a ``vni``: the VRF of an L3 VNI.
_VXLAN_VNI_VRF_RE = re.compile(
    r"^[^\S\n]+vrf[^\S\n]+(\S+)[^\S\n]*$", re.IGNORECASE,
)
#: ``vtep-peer <address>`` under a ``vni``: a static VTEP peer of the
#: VNI (HPE, AOS-CX 10.06 VXLAN EVPN Guide, ``vtep-peer``: "Adds a
#: VTEP peer to a VNI", in context ``config-vni``, an IPv4 address;
#: "The VNI must not have routing enabled").  The peers of a VNI
#: are its head-end flood list.  Up to 0.8.2 the line was counted
#: among the lines not read, and AOS-CX wrote no flood list.
_VXLAN_VTEP_PEER_RE = re.compile(
    r"^[^\S\n]+vtep-peer[^\S\n]+(\d+\.\d+\.\d+\.\d+)[^\S\n]*$",
    re.IGNORECASE,
)

#: What a row says of the VTEP's lines that are not read, by kind.
_VTEP_NOT_READ: dict[str, str] = {
    "default": (
        "{count} L3 VNI(s) of the default VRF (`routing` and no `vrf`); "
        "not translated"
    ),
    "no routing": (
        "{count} VNI(s) that name a VRF and say no `routing`; not translated"
    ),
    "vlan and routing": (
        "{count} VNI(s) that hold a VLAN and `routing` or a VRF: the "
        "VLAN's binding is read, the routing is not translated"
    ),
    "a second": (
        "{count} L3 VNI(s) of a VRF that an L3 VNI before it is for; the "
        "first is read, the rest are not translated"
    ),
    "peers of no VLAN": (
        "{count} `vtep-peer` line(s) of a VNI that binds no VLAN; not "
        "translated"
    ),
    "lines": "{count} other line(s) not read; not translated",
}


#: ``vrf <name>`` opens a top-level VRF declaration (single token, whole
#: line).  Distinct from the interface-level ``vrf attach`` (indented) and
#: from ``ssh server vrf mgmt`` / ``ntp vrf mgmt`` (different leading
#: keyword), so the anchored single-token match is unambiguous.
_VRF_DECL_RE = re.compile(r"^vrf\s+(\S+)\s*$", re.IGNORECASE)
#: ``rd <value>`` in a ``vrf`` stanza: the VRF's route distinguisher.
_VRF_RD_RE = re.compile(r"^[^\S\n]+rd[^\S\n]+(\S+)[^\S\n]*$", re.IGNORECASE)
#: ``route-target import|export|both <value> evpn`` in a ``vrf``
#: stanza (HPE's ``route-target {evpn}``, context ``config-vrf``).
_VRF_RT_RE = re.compile(
    r"^[^\S\n]+route-target[^\S\n]+(import|export|both)[^\S\n]+(\S+)"
    r"[^\S\n]+evpn[^\S\n]*$",
    re.IGNORECASE,
)
#: What a row says of the lines of ``vrf`` stanzas that are not read.
_VRF_NOT_READ = (
    "vrf: {count} line(s) of a VRF stanza not read (a setting other than "
    "`rd` and `route-target ... evpn`); not translated"
)

#: ``vlan <id>``, a stanza of one VLAN.  A line of several is
#: :data:`.._vlan_stanzas.VLAN_LIST_RE`'s.
_VLAN_TOP_RE = re.compile(r"^vlan\s+(\d+)\s*$", re.IGNORECASE)
#: A VLAN id in ASCII digits, no more of them than an id is read from:
#: an id of the switch's is 1 to 4094, and a longer run (or a digit of
#: another script, which ``\d`` takes and ``int`` reads) is none.
_A_VLAN_ID_RE = re.compile(r"[0-9]{1,10}")


def _vlan_declared(line: str) -> int | None:
    """The VLAN a top-level ``vlan <id>`` *line* declares, or ``None``
    where it declares none the switch has (an id outside 1-4094, or
    not in ASCII digits).  What :func:`_parse_vlans` reads, and what
    :func:`_rows_for_what_no_reader_takes` asks of a ``vlan`` line."""
    m = _VLAN_TOP_RE.match(line)
    if m is None or not _A_VLAN_ID_RE.fullmatch(m.group(1)):
        return None
    vid = int(m.group(1))
    return vid if 1 <= vid <= 4094 else None


_VLAN_NAME_RE = re.compile(r"^\s+name\s+(.+)", re.IGNORECASE)
_VLAN_DESC_RE = re.compile(r"^\s+description\s+(.+)", re.IGNORECASE)

#: ``ip route <dest>/<prefix> <gw> ...`` — a static route.  AOS-CX uses
#: CIDR destinations.  Group 4 is the gateway of a two-token next hop
#: (``ip route <dest> <iface> <gw>``); group 5 is the rest of the line,
#: read a word at a time by :func:`_route_tail`.
_STATIC_ROUTE_RE = re.compile(
    r"^ip\s+route\s+(\d+\.\d+\.\d+\.\d+)/(\d+)\s+(\S+)"
    r"(?:\s+(\d+\.\d+\.\d+\.\d+)(?=\s|$))?(.*)$",
    re.IGNORECASE,
)
#: ``ipv6 route <prefix>/<len> <nh> ...`` — the IPv6 form uses the
#: ``ipv6 route`` keyword (does not overlap ``^ip route``).  Group 3 is
#: the gateway of a two-token next hop (it must hold a colon, so that a
#: bare distance is not taken for it); group 4 is the rest of the line.
_STATIC_ROUTE_V6_RE = re.compile(
    r"^ipv6\s+route\s+([0-9A-Fa-f:]+/\d+)\s+(\S+)"
    r"(?:\s+([0-9A-Fa-f]*:[0-9A-Fa-f:]*)(?=\s|$))?(.*)$",
    re.IGNORECASE,
)
#: The words HPE documents after a route's next hop, each with the
#: number of words it takes: ``distance <1-255>``, ``vrf <name>``,
#: ``name <text>``, ``tag <n>``, ``track <n>`` and ``bfd``.  Only the
#: distance and the VRF are read; the rest are passed over whole, so
#: that a word they take is never read as one of these.
_ROUTE_TAIL_WORDS = {
    "distance": 1, "vrf": 1, "name": 1, "tag": 1, "track": 1, "bfd": 0,
}
#: The words HPE documents where a route's next hop goes that are no
#: next hop: ``nullroute`` ("packets are silently discarded and no ICMP
#: error notification is sent to the sender") and ``reject`` (discarded,
#: "and an ICMP error notification is sent to the sender").  Read as
#: the route's interface, the word was written onto other vendors as a
#: route out an interface called ``nullroute`` (up to 0.7.7).
#: ``nullroute`` is the tree's route that discards (a route out of
#: :data:`~netcanon.migration.canonical.intent.DISCARD_HOP`), and the
#: renderer writes it back (up to 0.8.2 it was left out with a row);
#: ``reject`` answers, which that route does not, and is left out with
#: a row.
_SILENT_DISCARD = "nullroute"
_REJECT = "reject"
#: A line that begins as a route does, for the routes the two patterns
#: above do not read (``ip route`` and ``ipv6 route``; ``ip
#: route-map`` is no route).
_ROUTE_LINE_RE = re.compile(r"^(?:ip|ipv6)[ \t]+route[ \t]", re.IGNORECASE)
#: The interface types whose name is a type word and a number apart
#: (``interface loopback 0``, ``interface vlan 11``, ``interface lag
#: 1.201``).  Where a route's next hop goes, the word and its number
#: are one name, the one the interface's own stanza makes
#: (:func:`_iface_name`); read a word at a time (up to 0.8.2),
#: ``loopback 77`` was a route out an interface called ``loopback``, at
#: distance 77.  No word of these is a next hop alone, so the number
#: after one is never the distance.  A name written joined
#: (``loopback77``) is left as it is written, the name the stanza
#: ``interface loopback77`` makes: a route is out the interface of the
#: tree whose name its line spells.  What the switch prints for a
#: route out such an interface is not established: no printout of one
#: was found.
_SPACED_TYPES = frozenset({"vlan", "lag", "loopback", "vxlan", "tunnel"})
_TYPE_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
#: A word that is a gateway after the number (matched whole, with
#: ``fullmatch``).  Each says where it begins, so that a search over a
#: long run of digits does not start again inside the run it has just
#: crossed.
_IPV4_WORD_RE = re.compile(r"(?<![\d.])\d+\.\d+\.\d+\.\d+")
_IPV6_WORD_RE = re.compile(r"(?<![0-9A-Fa-f:])[0-9A-Fa-f]*:[0-9A-Fa-f:]*")
#: The rows of :func:`_routes_not_held_rows`, a kind each, as each ends.
_ROUTES_NOT_HELD: dict[str, str] = {
    "discard": (
        "route(s) that discard and answer with an ICMP error (reject): "
        "the tree's route that discards answers nothing; not translated"
    ),
    "no_next_hop": (
        "route(s) that state no next hop (a keyword where the next hop "
        "goes); not translated"
    ),
    "unread": "route line(s) not read; not translated",
}
#: A distance, in the digits ``int`` is sure to take: HPE's range is 1
#: to 255, and a longer run (or a digit of another script) is no
#: distance of the switch's.
_ROUTE_DISTANCE_RE = re.compile(r"[0-9]{1,10}")

#: ``interface vlan <N>`` SVI name (post-capture; the canonical name is
#: the space-separated ``vlan N``).
_SVI_NAME_RE = re.compile(r"^vlan\s+(\d+)$", re.IGNORECASE)

#: PortIdentity kind -> IANA ifType hint.  AOS-CX declares no ifType, so
#: this is inferred from the name shape (declared lossy in the matrix).
_KIND_TO_IFTYPE: dict[str, str] = {
    "physical": "ianaift:ethernetCsmacd",
    "svi": "ianaift:l3ipvlan",
    "lag": "ianaift:ieee8023adLag",
    "loopback": "ianaift:softwareLoopback",
    "mgmt": "ianaift:ethernetCsmacd",
    "vtep": "ianaift:tunnel",
}


def _infer_type(iface_name: str) -> str:
    """Best-effort IANA ifType from the AOS-CX interface-name shape."""
    kind = _port_names.classify_port_name(iface_name).kind
    return _KIND_TO_IFTYPE.get(kind, "ianaift:other")


def _default_enabled(iface_name: str) -> bool:
    """Return the AOS-CX default admin-state for an interface by name.

    Loopbacks and VLAN interfaces come up without a ``no shutdown``;
    every other kind (physical / mgmt / LAG / VXLAN) is admin-down
    until a ``no shutdown`` says otherwise.  An explicit ``shutdown`` /
    ``no shutdown`` line in the stanza overrides this.

    What says so is the device's printout and HPE's own templates.
    Every port, LAG and ``interface mgmt`` of the committed captures
    prints ``no shutdown`` or ``shutdown``; no ``interface vlan``
    stanza prints either, though each carries the addresses and the
    routing of a working fabric (HPE's published DCN configs among
    them).  HPE's ``aoscx-ansible-dcn-workflows`` templates write ``no
    shutdown`` under every port, LAG, ``interface mgmt`` and
    ``interface vxlan``, and under no ``interface vlan``.  Read as down,
    every VLAN interface of an AOS-CX config was written ``shutdown``
    onto every target.  A VLAN interface is one by either spelling
    AOS-CX prints (``vlan 101``, and ``vlan101`` on 10.03): see
    ``port_names._LOGICAL_PATTERNS``.
    """
    return _port_names.classify_port_name(iface_name).kind in ("loopback", "svi")


def _lag_sort_key(name: str) -> tuple[int, int]:
    """Stable sort key grouping ``lag <N>`` numerically."""
    m = re.match(r"^lag\s+(\d+)$", name, re.IGNORECASE)
    return (0, int(m.group(1))) if m else (1, 0)


# ---------------------------------------------------------------------------
# Text that is no line of the config
# ---------------------------------------------------------------------------

#: ``banner motd`` / ``banner exec`` in column 0, and the delimiter
#: (HPE: ``banner {motd | exec} <DELIMITER>``, "the character used to
#: terminate the input string").  ``show running-config`` prints the
#: line with ONE character after the type and nothing after it, and the
#: body as it was typed on the lines below; the character is usually
#: ``!`` (a published sample prints ``$``), so it is taken from the
#: line.  The match ends where the delimiter begins.  ``banner motd``
#: with nothing after it opens nothing, nor does ``no banner ...``.
_OPENS_A_BANNER_RE = re.compile(r"^banner[ \t]+(?:motd|exec)[ \t]+(?=[^ \t])", re.IGNORECASE)

#: Said of a banner that is still open at the end of the text.  Each
#: sentence quotes nothing of the text, and names no delimiter: the
#: delimiter is the operator's.
UNENDED_BODY_MESSAGE = (
    "aruba_aoscx: line {line} opens a banner that runs to the end of "
    "this text: a banner ends at the first later line that ends with "
    "the character written after `banner motd` or `banner exec`, and "
    "this one has none.  Read as it stands, every line after line "
    "{line} is the banner's text, and no line of it is configuration.  "
    "Paste the output of `show running-config` whole."
)
#: Said of a banner line with more than one character after its type.
MORE_ON_THE_OPENER_MESSAGE = (
    "aruba_aoscx: line {line} opens a banner with more than one "
    "character after `banner motd` or `banner exec`.  `show "
    "running-config` prints that line with the one character that ends "
    "the banner after it and nothing else, and the banner's text on the "
    "lines below; so where this banner ends, and where the "
    "configuration goes on, cannot be told.  Paste the output of `show "
    "running-config` whole."
)
#: Said of a line of a banner that ends with the delimiter after text of
#: its own, where more of the text could follow it
#: (:meth:`_LinesAfterABanner.text_may_go_on`).
TWO_READINGS_MESSAGE = (
    "aruba_aoscx: line {line} is a line of a banner that ends with the "
    "character that ends the banner, after text of its own, and a later "
    "line ends with that character too.  The switch prints the end of a "
    "banner that way, and a line of the banner's own text can read the "
    "same, so the lines after line {line} are either configuration or "
    "more of the banner, and the printout does not say which.  A banner "
    "is not translated: remove the banner's lines from this text and "
    "translate the rest."
)

#: Said of a text with no indentation whose stanzas have their bodies
#: at the left margin (:func:`_refuse_a_flat_text`).  It quotes
#: nothing of the text, and gives this parser's reason, not the
#: switch's: what the switch makes of such a text is not established
#: here.
FLAT_TEXT_MESSAGE = (
    "aruba_aoscx: this text has no indentation.  No line but a comment "
    "begins with white space.  `show running-config` prints the lines of a "
    "stanza indented under it, and this parser tells which lines "
    "belong to a stanza by their indentation, so it cannot tell where "
    "a stanza of this text ends: line {line} opens one, and the line "
    "after it is at the left margin.  "
    "Paste the output of `show running-config` as the switch prints "
    "it, with its indentation."
)

#: The headers of the stanzas this parser reads by their indentation
#: (``interface``, ``vlan``, ``vrf``).
#: In a text with no indentation, one of them followed by a line that
#: is none of them, no ``!``, no comment, no ``exit`` and no ``end``
#: has its body at the left margin
#: (:func:`.._scanner.first_flat_stanza`).
_STANZA_HEADERS = (_IFACE_RE, _VLAN_TOP_RE, VLAN_LIST_RE, _VRF_DECL_RE)


def _ends_at_the_end_of_a_line(delimiter: str) -> Callable[[str, int], bool]:
    """A banner that ends at the first line that ENDS with *delimiter*,
    white space after it allowed, compared by case.  The switch prints
    a banner's stored text and then the delimiter and a line end: alone
    on a line, or at the end of the text's last line.  So a delimiter
    with text after it on its line is the text's own, never the end;
    the whole line that ends the banner is the banner's."""

    def ends(text: str, number: int) -> bool:
        return text.rstrip().endswith(delimiter)

    return ends


class _LinesAfterABanner:
    """What the lines of a text say about a banner's last line.

    Nothing is read until a banner has a last line with text in front
    of its delimiter, which most have not.  Then the text is read once
    for the last line that ends with each character a banner opened
    with, and once more, by a cursor that only goes forward, for the
    line after each such last line.  No list of the lines is made.
    """

    def __init__(self, raw: str) -> None:
        self._raw = raw
        self._last_ending: dict[str, int] | None = None
        self._cursor = iter(ticked(_lines(raw)))
        self._read_to = 0

    def _last_line_ending_with(self, delimiter: str) -> int:
        if self._last_ending is None:
            last: dict[str, int] = {}
            opened: set[str] = set()
            for number, (start, stop, _) in enumerate(ticked(_lines(self._raw)), 1):
                line = self._raw[start:stop]
                match = _OPENS_A_BANNER_RE.match(line)
                if match is not None:
                    opened.add(line[match.end():].rstrip())
                kept = line.rstrip()
                if kept and kept[-1] in opened:
                    last[kept[-1]] = number
            self._last_ending = last
        return self._last_ending.get(delimiter, 0)

    def _next_line_with_text(self, number: int) -> str | None:
        """The first line after line *number* that is not empty, without
        its white space.  A later question asks about a later line: the
        banner this one is for ends at *number* or is refused."""
        for _ in islice(self._cursor, number - self._read_to):
            pass
        self._read_to = max(self._read_to, number)
        for start, stop, _ in self._cursor:
            self._read_to += 1
            following = self._raw[start:stop].strip()
            if following:
                return following
        return None

    def text_may_go_on(self, number: int, delimiter: str) -> bool:
        """Whether the banner's text could go on past line *number*, a
        line that ends with *delimiter* after text of its own, with
        something else read as configuration if it does.

        It cannot where no later line ends with the delimiter, since a
        banner has an end.  And it makes no difference where the next
        line that is not empty is the delimiter alone: that line is the
        banner's end on the one reading, and on the other a comment
        (under the usual ``!``) or the end of a text that held the
        delimiter, and the configuration goes on after it on both.
        """
        if self._last_line_ending_with(delimiter) <= number:
            return False
        return self._next_line_with_text(number) != delimiter


def _opens_a_body(text: str, number: int, after: _LinesAfterABanner) -> Body | None:
    """The banner *text* opens, or ``None`` (:func:`without_banner_bodies`)."""
    match = _OPENS_A_BANNER_RE.match(text)
    if match is None:
        return None
    delimiter = text[match.end():].rstrip()
    if len(delimiter) > 1:
        raise ParseError(
            MORE_ON_THE_OPENER_MESSAGE.format(line=number),
            path=f"line {number}", snippet="",
        )
    ends = _ends_at_the_end_of_a_line(delimiter)

    def ends_on_every_reading(line: str, at: int) -> bool:
        if not ends(line, at):
            return False
        if line.strip() != delimiter and after.text_may_go_on(at, delimiter):
            raise ParseError(TWO_READINGS_MESSAGE.format(line=at), path=f"line {at}", snippet="")
        return True

    return Body(ends_on_every_reading)


def without_banner_bodies(raw: str) -> str:
    """*raw* with every line of each banner made empty, keeping its
    number (:func:`.._scanner.without_text_bodies`).

    A banner (:data:`_OPENS_A_BANNER_RE`) ends at the first later line
    that ends with its delimiter, white space after it allowed; the
    delimiter is compared by case, and one with text after it on its
    line is the text's.  A line that ends with the delimiter after text
    of its own (``WARNING!``) is printed for a banner's last line and
    can be a line of its text, and nothing in the printout tells which.
    Where the two readings would read other lines as configuration, it
    is refused (:data:`TWO_READINGS_MESSAGE`).  Still read as the end,
    with nothing to tell it from the printed one: a line of the text
    that is the delimiter ALONE (a known limitation).  Not handled: a
    ``ta-certificate`` paste (its lines are base64, which no reader
    takes).

    Raises:
        ParseError: A banner has no end before the end of the text; its
            line has more than one character after its type; a line of
            one ends with the delimiter and can be read two ways; or a
            line of one ends in another character than a line feed.
            Each message names the line and quotes nothing of the text.
    """
    after = _LinesAfterABanner(raw)
    return without_text_bodies(
        raw,
        lambda text, number: _opens_a_body(text, number, after),
        UNENDED_BODY_MESSAGE,
        codec="aruba_aoscx",
    )


def _refuse_a_flat_text(raw: str) -> None:
    """Raise :class:`ParseError` for a text with no indentation whose
    stanzas have their bodies at the left margin.

    This parser reads a stanza's lines by their indentation.  Without it, it
    read a body line as a line of the top level: every interface address,
    description and VLAN membership was lost, and every interface was read
    as shut (its ``no shutdown`` a line of the body), and no job said a line
    was not read.  Reading such a text by the mode each command leaves open,
    as the CLI is typed into, would need every mode's words, which no vendor
    page lists; what the device itself makes of such a text is not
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


# ---------------------------------------------------------------------------
# Lines in column 0 that nothing translates
# ---------------------------------------------------------------------------

#: The lines in column 0 a reader of this module takes, every one of
#: them, by what each reader asks of a line: a pattern's ``match``, or
#: a function that gives what the line holds and nothing where it is
#: not read.  An ``interface`` header is a record, a LAG, the VTEP or
#: a row of its own (a sub-interface whose tag statement is not read,
#: a VTEP that is shut); a ``vlan`` line is a VLAN where its id is one
#: a switch has; an ``ip route`` or ``ipv6 route`` line is a route, or
#: counted in a row for the routes that are not held
#: (:func:`_routes_not_held_rows`).  The readers that read one line of
#: a kind are :data:`_READ_ONCE`, and the local users are read one
#: line a name (:func:`_rows_for_what_no_reader_takes`).  The lines of
#: the management plane are read with the whole text in view (a time
#: server is the tree's only where the client is enabled, a domain only
#: where no domain list overrides it), and are the lines
#: :func:`.management_plane.read_management_plane` says it took.  A
#: reader that is added to the parse is added to one of them, and the
#: other way round.
_TOP_LEVEL_READERS: tuple[Callable[[str], object], ...] = (
    _IFACE_RE.match,
    _ROUTER_VRRP_RE.match,
    _VRF_DECL_RE.match,
    _vlan_declared,
    VLAN_LIST_RE.match,
    _ROUTE_LINE_RE.match,
    _SNMPV3_USER_RE.match,
    _SNMP_COMMUNITY_RE.match,
    _enables_snmp_on_the_default_vrf,
    _SNMP_V3_ONLY_RE.match,
)

#: The readers that read the first line of their kind and no other,
#: each giving the match it reads or ``None``: the tree holds one
#: hostname, SNMP location and contact.  A later line of the kind is in
#: no output, and a row says so.  Every ``snmp-server community`` is
#: read, or counted in the row of communities left out
#: (:func:`_parse_communities`).
_READ_ONCE: tuple[Callable[[str], re.Match[str] | None], ...] = (
    _HOSTNAME_RE.search,
    _SNMP_LOCATION_RE.search,
    _SNMP_CONTACT_RE.search,
)

#: Words of a session, not of the configuration: a pasted ``configure
#: terminal``, ``end`` or ``write memory`` holds nothing to translate.
_SESSION_WORDS = frozenset({"configure", "end", "exit", "write"})

#: The words AOS-CX configurations begin a line in column 0 with, which
#: a row may show: the words the committed AOS-CX inputs begin such a
#: line with (and take back with ``no``), the words of the public
#: AOS-CX configurations on GitHub that more than one of them begins
#: such a line with, and the words this module's readers and the
#: AOS-CX Tier-3 patterns read (``ipv6``, ``class``, ``policy``,
#: ``vsf``).  A line that begins with another word is said all the
#: same, in a row that counts such lines and shows none of their text
#: (:func:`_rows_for_what_no_reader_takes`).  A word missing here
#: costs a row its name, never the row.
_COMMAND_WORDS = frozenset({
    "aaa", "access-list", "apply", "aruba-central", "banner", "class",
    "clock", "configuration-lockout", "evpn", "hostname", "https-server",
    "interface", "ip", "ipv6", "led", "lldp", "logging", "loop-protect",
    "nae-script", "ntp", "policy", "profile", "radius-server",
    "route-map", "router",
    "snmp-server", "snmpv3", "spanning-tree", "ssh", "system",
    "tacacs-server", "user", "vlan", "vrf", "vsf", "vsx",
})

#: The words of :data:`_COMMAND_WORDS` whose second word says which of
#: their commands a line is (``ntp server``, ``spanning-tree mode``,
#: ``router vrrp``, ``ssh server``).  After any other the second word
#: is often a name the operator chose (``hostname``, ``user``,
#: ``vrf``, ``route-map``, ``profile``), which a row does not show
#: (``_tier3_detection.command_label``).  ``logging`` is not one:
#: AOS-CX takes a syslog server's address, FQDN or host NAME straight
#: after the word (HPE's AOS-CX command reference, ``logging``), and
#: a name is a value.
_FAMILIES = frozenset({
    "aaa", "access-list", "apply", "banner", "class", "clock",
    "configuration-lockout", "https-server", "ip", "ipv6", "led", "lldp",
    "loop-protect", "ntp", "radius-server", "router", "snmp-server",
    "snmpv3",
    "spanning-tree", "ssh", "system", "tacacs-server",
})


def _line_at(raw: str, start: int) -> str:
    """The line of *raw* that begins at *start*, as
    ``str.splitlines`` gives it."""
    end = raw.find("\n", start)
    return raw[start : end if end != -1 else len(raw)].splitlines()[0]


def _rows_for_what_no_reader_takes(
    raw: str, management: set[str] | None = None,
) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for the lines in column
    0 that nothing translates.

    A line in column 0 is a statement of the top level, or the header
    of a stanza whose lines are under it.  One that no reader takes --
    :data:`_TOP_LEVEL_READERS`, the line each of :data:`_READ_ONCE`
    reads, the first ``user`` line of each name, a line a Tier-3
    pattern gives a row of its own
    (``_tier3_detection.is_an_aoscx_section_line``) -- and that is not
    a word of a session (:data:`_SESSION_WORDS`) is in no output, and
    a row says so (``_tier3_detection.unread_top_level_rows``): a row
    of its command word (:data:`_COMMAND_WORDS`, :data:`_FAMILIES`),
    one for each kind of line, past
    ``_tier3_detection.LEFT_OUT_ROWS_SHOWN`` of them one that counts
    the rest; a line that begins with a word AOS-CX configurations are
    not seen to begin with is counted in one row, with the number of
    the first such line and nothing of its text
    (``_tier3_detection.no_command_row``), which is no sign that the
    text was a config.  A line that does not begin with a letter
    (``!Version``, a comment) is no command, and is not counted.

    Up to 0.7.7 only the kinds a Tier-3 pattern named had a row, and an
    AOS-CX config's VSX and EVPN stanzas, its NTP, DNS and SSH
    settings, its spanning tree, its prefix lists, its TACACS servers
    and the access lists it applies were in no output and no row, in
    jobs that said ``completed``.  So every line is asked, not a list
    of kinds, as the Arista EOS, Cisco NX-OS and OS10 parsers ask
    them.  Not reached: a line of a stanza (indented) that the
    stanza's reader does not take; and a banner, whose lines -- the
    one that opens it among them -- are text, emptied before any
    reader (:func:`without_banner_bodies`).

    Args:
        raw: The text the readers are given, its banners emptied
            (:func:`without_banner_bodies`) and before any stanza is
            taken out of it, so that a line has the number it has in
            the text that was pasted.
        management: The lines the management plane's reader took of
            *raw* (:attr:`.management_plane.Read.taken`); read here
            where not given.

    Returns:
        The rows, in the order their lines come; the row that counts
        lines with no known command word last.
    """
    if management is None:
        management = read_management_plane(raw).taken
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
        user = _USER_RE.match(line)
        if user is not None:
            # The first line of a name is read, a later one is not
            # (``_parse_local_users``).
            if user.group(1) in users:
                return False
            users.add(user.group(1))
            return True
        if line in management or any(reader(line) for reader in _TOP_LEVEL_READERS):
            return True
        return is_an_aoscx_section_line(line)

    return unread_top_level_rows(
        raw,
        taken=taken,
        command_words=_COMMAND_WORDS,
        families=_FAMILIES,
        session_words=_SESSION_WORDS,
    )


def parse_intent(raw: str) -> CanonicalIntent:
    """Parse AOS-CX ``show running-config`` output into a
    :class:`CanonicalIntent`.

    Raises:
        ParseError: If the input is empty or looks like XML / JSON
            rather than AOS-CX CLI text; or if a banner cannot be told
            from the configuration (:func:`without_banner_bodies`);
            or if the text has no indentation
            (:func:`_refuse_a_flat_text`).
    """
    if not raw.strip():
        raise ParseError("aruba_aoscx: empty input", snippet="")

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
            f"aruba_aoscx: input looks like {shape.upper()}, not AOS-CX "
            f"CLI.  Paste the output of `show running-config`.",
            snippet=raw.lstrip()[:120],
        )
    # A text with no indentation is refused in words, before any
    # reader takes a stanza's body for lines of the top level.
    _refuse_a_flat_text(raw)
    # The domain, the resolvers and the time servers, read from the
    # lines of the top level with the whole text in view
    # (:mod:`.management_plane`).
    management = read_management_plane(raw)
    # The trap hosts, whose lines are taken where they are read and are
    # rows where they are not (:func:`_parse_trap_hosts`).
    trap_hosts = _parse_trap_hosts(raw)
    # Each line in column 0 that no reader below takes is a row, asked
    # before any stanza is taken out so that a row's line number is the
    # line's in the text that was pasted; the rows go after every other.
    top_level = _rows_for_what_no_reader_takes(
        raw, management.taken | trap_hosts.taken,
    )

    intent = CanonicalIntent(
        source_vendor="aruba_aoscx",
        source_format="cli-aoscx",
    )
    # A header that names more than one interface (``interface
    # 1/1/1-1/1/4``, ``interface lag 1-2``, ``interface vlan 10,12``)
    # has its stanza taken out, and its header line is a row, which
    # holds the job where lines under it are lost: read for one name it
    # was an interface called for the range, or the first LAG or VLAN
    # with every line of them all.
    raw, headers = without_keyword_or_range_stanzas(raw)
    # A sub-interface whose tag statement is not one VLAN id
    # (``encapsulation dot1q 0``, a number above 4094, a second word)
    # is taken out before any reader sees it, and a row says the
    # statement: read for its first number it was a tag no VLAN has,
    # or another tag than the one stated.  The codec's ``parse()``
    # keeps the row beside the Tier-3 rows.
    raw, unread = without_unread_tags(raw, _is_tag_statement, _tag_read)
    intent.dropped_tier3_sections = [*keyword_stanza_rows(headers), *unread]

    intent.hostname = _extract_hostname(raw)
    # The names of the roles this config defines, each once: an account
    # in one is written with a comment line for the operator, since no
    # output defines it (:mod:`netcanon.migration._roles`).
    intent.roles_defined = list(dict.fromkeys(
        m.group(1) for m in ticked(_USER_GROUP_RE.finditer(raw))
    ))
    intent.source_version = _extract_version(raw)

    # Active-gateway anycast (Phase 3): the per-SVI `active-gateway ip
    # mac` (first occurrence) is the chassis-wide anycast MAC.  The
    # per-SVI `active-gateway ip <vip>` is harvested into
    # virtual_gateway_address by :func:`_parse_interfaces`.
    switch_mac = _switch_gateway_mac(raw)
    if switch_mac:
        intent.anycast_gateway_mac = switch_mac

    # VRF declarations (``vrf <name>`` top-level), with their ``rd`` and
    # ``route-target ... evpn`` lines; per-interface ``vrf attach``
    # membership is set by :func:`_parse_interfaces`.
    intent.routing_instances, vrf_rows = _parse_routing_instances(raw)
    intent.dropped_tier3_sections.extend(vrf_rows)

    not_read: dict[str, dict[str, None]] = {}
    vrrp = _VrrpRead(_ROUTER_VRRP_RE.search(raw) is not None)
    stated = _address_lines()
    gateways: dict[int, str] = {}
    intent.interfaces = _parse_interfaces(raw, not_read, vrrp, stated, gateways)
    intent.dropped_tier3_sections.extend(_not_read_rows(not_read))
    intent.dropped_tier3_sections.extend(rows_of_headers(
        raw, _IFACE_RE.match, _iface_name, intent.interfaces,
    ))
    intent.dropped_tier3_sections.extend(stated.finish(intent.interfaces))
    intent.dropped_tier3_sections.extend(vrrp.rows())
    intent.dropped_tier3_sections.extend(
        left_out_rows(vrrp.left_out, rest="disabled-vrrp"),
    )

    vlans = _parse_vlans(raw)
    intent.vlans = vlans.vlans
    intent.dropped_tier3_sections.extend(vlans.rows())
    # Derive VLAN records from ``interface vlan <N>`` SVIs with no matching
    # top-level ``vlan`` stanza (mirrors cisco_nxos) so VLAN-centric
    # downstream codecs don't silently drop the SVI's L3 config.
    _synthesize_vlans_from_svis(intent)

    routes_not_held: dict[str, set[str]] = {kind: set() for kind in _ROUTES_NOT_HELD}
    intent.static_routes = _parse_static_routes(raw, routes_not_held)
    intent.dropped_tier3_sections.extend(_routes_not_held_rows(routes_not_held))

    # LAGs (Phase 2) — ``interface lag N`` declares the LAG; per-member
    # ``lag N`` lines + the stanza's ``lacp mode`` contribute.
    intent.lags = _parse_lags(raw)

    # Local users (Phase 2) — ``user <name> group <group> password
    # ciphertext <blob>``.
    intent.local_users = _parse_local_users(raw)

    # SNMP (Phase 2b) — v2c community + system-location / system-contact
    # + v3 USM users + the trap hosts read above.
    intent.snmp, community_rows = _parse_snmp(raw, trap_hosts)
    intent.dropped_tier3_sections.extend(community_rows)

    # The domain, the resolvers and the time servers of the ``default``
    # VRF; a server left out is a row.
    intent.domain = management.domain
    intent.dns_servers = management.dns_servers
    intent.ntp_servers = management.ntp_servers
    intent.timezone = management.timezone
    intent.dropped_tier3_sections.extend(management.rows)

    # VXLAN (Phase 4) — L2 VLAN↔VNI bindings from the ``interface vxlan``
    # VTEP (``vni N / vlan N``) + the switch-level ``source ip``.
    intent.vxlan_vnis, vteps_left_out, l3_by_vrf, vtep_rows = _parse_vxlan(raw)
    intent.dropped_tier3_sections.extend(
        left_out_rows(vteps_left_out, rest="shutdown"),
    )
    intent.dropped_tier3_sections.extend(vtep_rows)
    _give_l3_vnis(intent, l3_by_vrf)
    # After every VRF and route the config states: the VRF of the
    # management port, which it does not, and the port's gateway.
    give_the_management_vrf(intent, gateways)
    # The VTEP's ``source ip`` is an address: the interface whose first
    # address it is is the source a target that names one writes.
    vtep_source_by_its_address(intent)

    # Shared switchport→VLAN projection: mirror per-port switchport state
    # into the VLAN-centric tagged/untagged lists so VLAN-centric
    # renderers can emit the membership.  The phantom-VLAN guard
    # (snapshot legitimate VLAN ids before, prune after) mirrors
    # cisco_nxos — a wide ``vlan trunk allowed`` range must not inflate
    # tree.vlans with phantom records.
    from ...canonical.transforms import (
        project_switchport_to_vlan,
        switchport_declared_vlan_ids,
    )
    # Keep every VID the switchport config declares: access / native
    # singles, plus the members of any ``vlan trunk allowed`` list narrow
    # enough to be a specific declaration.  Only VIDs appearing solely in
    # a WIDE trunk-allowed range are dropped as possible phantoms.
    # See ``canonical.transforms.switchport_declared_vlan_ids``.
    legitimate_vlan_ids = (
        {v.id for v in intent.vlans} | switchport_declared_vlan_ids(intent)
    )
    project_switchport_to_vlan(intent, keep=legitimate_vlan_ids)
    intent.vlans = [v for v in intent.vlans if v.id in legitimate_vlan_ids]

    intent.dropped_tier3_sections.extend(top_level)
    intent.dropped_tier3_sections.extend(rows_of_server_groups(raw))

    logger.debug(
        "aruba_aoscx parsed: hostname=%r ifaces=%d vlans=%d routes=%d "
        "vrfs=%d lags=%d users=%d (input=%d chars)",
        intent.hostname,
        len(intent.interfaces),
        len(intent.vlans),
        len(intent.static_routes),
        len(intent.routing_instances),
        len(intent.lags),
        len(intent.local_users),
        given,
    )
    return intent


def _extract_hostname(raw: str) -> str:
    m = _HOSTNAME_RE.search(raw)
    return m.group(1) if m else ""


def _extract_version(raw: str) -> str:
    """Return the AOS-CX release string from the ``!Version`` banner.

    Stored as :attr:`CanonicalIntent.source_version` (metadata).  On a
    same-vendor render the device's own release is echoed rather than
    relabelled with a constant (#297); a cross-vendor render synthesises
    a fresh banner.  The ``!Version ArubaOS-CX`` probe prefix is preserved.
    """
    m = _VERSION_RE.search(raw)
    return m.group(1) if m else ""


def _parse_routing_instances(
    raw: str,
) -> tuple[list[CanonicalRoutingInstance], list[str]]:
    """Extract top-level ``vrf <name>`` stanzas.

    A VRF is a ``vrf <name>`` line, with a body where it has an RD or
    route-targets: ``rd <value>`` and ``route-target import|export|both
    <value> evpn`` at the body's own depth (HPE, AOS-CX 10.06 VXLAN
    EVPN Guide, which prints ``vrf VRF1`` / ``rd 65001:1`` /
    ``route-target export 65001:1 evpn`` / ``route-target import
    65001:1 evpn``).  ``both`` is an import and an export.  Up to 0.8.2
    the body was not read, and the RD and the route-targets were in no
    output and no row, in jobs that said ``completed``.  Any other line
    of a body (another setting, or one deeper than the body) is counted
    in a ``vrf:`` row, which shows no VRF's name: a name is the
    operator's.  A VRF met twice is one record, and a route-target
    written twice is one.  References such as ``ssh server vrf mgmt``
    do NOT match this anchored single-token pattern.

    Returns:
        The VRFs, in the order they are declared, and the rows.
    """
    instances: list[CanonicalRoutingInstance] = []
    by_name: dict[str, CanonicalRoutingInstance] = {}
    current: CanonicalRoutingInstance | None = None
    depth: str | None = None
    unread = 0
    once = Uniques()
    for line in ticked(raw.splitlines()):
        m = _VRF_DECL_RE.match(line)
        if m:
            name = m.group(1)
            current = by_name.get(name)
            if current is None:
                current = by_name[name] = CanonicalRoutingInstance(name=name)
                instances.append(current)
            depth = None
            continue
        if current is None:
            continue
        if line and not line[0].isspace():
            current = None
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("!"):
            continue
        indent = line[: len(line) - len(line.lstrip())]
        if depth is None:
            depth = indent
        rd = _VRF_RD_RE.match(line) if indent == depth else None
        if rd:
            current.route_distinguisher = rd.group(1)
            continue
        rt = _VRF_RT_RE.match(line) if indent == depth else None
        if rt:
            kind = rt.group(1).lower()
            if kind in ("import", "both"):
                once.add(current.rt_imports, rt.group(2))
            if kind in ("export", "both"):
                once.add(current.rt_exports, rt.group(2))
            continue
        unread += 1
    rows = [_VRF_NOT_READ.format(count=unread)] if unread else []
    return instances, rows


def _give_l3_vnis(intent: CanonicalIntent, l3_by_vrf: dict[str, int]) -> None:
    """Put each L3 VNI the VTEP holds on its VRF's record, making the
    record where the config declares no such VRF (as the Arista EOS
    parser makes one for ``vxlan vrf <name> vni <N>``)."""
    by_name = {ri.name: ri for ri in intent.routing_instances}
    for name, vni in ticked(l3_by_vrf.items()):
        ri = by_name.get(name)
        if ri is None:
            ri = CanonicalRoutingInstance(name=name)
            intent.routing_instances.append(ri)
        ri.l3_vni = vni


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
    VLAN id and nothing after it, else ``None``.

    HPE documents the command in the sub-interface context
    (``config-subif``) with one VLAN id, 1 to 4094 (AOS-CX
    Fundamentals Guide, 6300/6400 from 10.08 and the 8100, 83xx and
    10000 series, "encapsulation dot1q"), and its example gives the
    sub-interface a tag that is not its number: ``interface
    1/1/1.201`` with ``encapsulation dot1q 10``.  Anything else -- 0, a
    number above 4094, a second word -- is not one the tree holds.
    """
    words = statement.split()
    if len(words) != 3:
        return None
    vid = a_tag(words[2])
    return None if vid is None else (vid, None)


def _on_shutdown_line(states: UpOrDown, name: str, line: str) -> bool:
    """Read *line* of a stanza of the interface *name* into *states* if
    it is ``shutdown`` or ``no shutdown``, and say whether it was one."""
    if _SHUTDOWN_RE.match(line):
        states.line(name, up=False)
        return True
    if _NO_SHUTDOWN_RE.match(line):
        states.line(name, up=True)
        return True
    return False


def _on_tag_line(current: dict, line: str) -> bool:
    """Read *line* of the stanza *current* if it is a tag statement,
    and say whether it was one.

    The tag of a sub-interface is its ``dot1q_vlan`` (not its
    ``access_vlan``: a routed sub-interface is not an access port).  A
    statement that is not read whole has taken its stanza out already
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


def _is_a_sub_interface(name: str) -> bool:
    """Whether *name* is a sub-interface of a port or a LAG
    (:func:`.port_names.is_a_sub_interface`, which the renderer asks
    too)."""
    return _port_names.is_a_sub_interface(name)


def _new_iface_scratch(name: str) -> dict:
    """Fresh per-interface parse-time scratch dict.

    Single source of truth for the field set so the two stanza-open sites
    in :func:`_parse_interfaces` can't drift apart.  ``enabled`` defaults
    type-aware (loopbacks and VLAN interfaces up, everything else down
    — see :func:`_default_enabled`).
    """
    return {
        "name": name,
        "description": "",
        "enabled": _default_enabled(name),
        "type": _infer_type(name),
        "mtu": None,
        "ip_mtu": None,
        "ipv4": [],
        "ipv6": [],
        "vrf": "",
        # The management port's ``default-gateway``, by its family.
        "gateways": {},
        "switchport_mode": None,
        "access_vlan": None,
        "trunk_native": None,
        "lag_member_of": None,
        # The 802.1Q tag of a sub-interface (``encapsulation dot1q``).
        "dot1q_vlan": None,
        # Active-gateway anycast: every per-SVI `active-gateway ip
        # <vip>`, in order, each put on the address that holds it in
        # _build_canonical_interface (_gateways_of_v4).
        "active_gw_ips": [],
        # ``active-gateway ipv6 <vip>``: on the first global IPv6
        # address that holds it (_build_canonical_interface).
        "active_gw_ip6": None,
        # The indent of the ``vrrp`` line whose block is open, and the
        # group and family of the block where it is read.
        "vrrp_depth": None,
        "vrrp_block": None,
    }


def _iface_name(m: re.Match) -> str:
    """Reconstruct the canonical interface name from an :data:`_IFACE_RE`
    match: the type token plus the optional space-separated index."""
    base = m.group(1)
    idx = m.group(2)
    return f"{base} {idx}" if idx else base


def _on_what_no_reader_takes(
    current: dict, line: str, not_read: dict[str, dict[str, None]],
) -> bool:
    """Note *line* of the stanza *current* in *not_read* if it states
    what no reader takes, or is a line of a ``vrrp`` block, and say
    whether it was one.

    A line indented below a ``vrrp`` line is the group's: its
    ``shutdown`` is not the interface's.  The first line that is not,
    or the block's ``exit``, ends the block.  A block of the form
    :data:`_VRRP_BLOCK_RE` is read (:func:`_vrrp_body`); a ``vrrp``
    line of another form is noted, and its block with it.
    """
    depth = current.get("vrrp_depth")
    if depth is not None:
        if len(line) - len(line.lstrip()) > depth:
            if current.get("vrrp_block") is not None:
                _vrrp_body(line, current)
            return True
        current["vrrp_depth"] = None
        current["vrrp_block"] = None
    block = _VRRP_BLOCK_RE.match(line)
    if block and 1 <= int(block.group("group")) <= 255:
        gid, af = int(block.group("group")), block.group("af").lower()
        group = _vrrp_group(current, gid)
        group["families"].setdefault(af, [])
        # A family is down until its block says ``no shutdown``.
        group["up"].setdefault(af, False)
        current["vrrp_depth"] = len(line) - len(line.lstrip())
        current["vrrp_block"] = (gid, af)
        return True
    if _VRRP_GROUP_RE.match(line):
        current["vrrp_depth"] = len(line) - len(line.lstrip())
        current["vrrp_block"] = None
        kind = "vrrp"
    elif _MGMT_GATEWAY_RE.match(line):
        if read_the_gateway(current["name"], line, current["gateways"]):
            return True
        kind = "default-gateway"
    elif _IP_STATIC_RE.match(line):
        if _read_the_management_address(current, line):
            return True
        kind = "ip static"
    elif client := _IP_DHCP_RE.match(line):
        if client.group(1) or current["name"].lower().startswith(("mgmt", "vlan")):
            current["dhcp_client"] = not client.group(1)
            not_read.get("ip dhcp", {}).pop(current["name"], None)
            return True
        kind = "ip dhcp"
    elif _LAG_HASH_RE.match(line):
        kind = "hash"
    else:
        return False
    not_read.setdefault(kind, {})[current["name"]] = None
    return True


def _vrrp_group(current: dict, gid: int) -> dict:
    """Get-or-create the scratch of VRRP group *gid* of the interface
    scratch *current*: one record for both families of a group, as
    the tree holds one."""
    return current.setdefault("vrrp_groups", {}).setdefault(gid, {
        "families": {},
        "held": set(),
        "primaries": {},
        "priority": {},
        "up": {},
    })


def _vrrp_body(line: str, current: dict) -> None:
    """Read *line* of the VRRP block open on the interface scratch
    *current* (``vrrp <VRID> address-family ipv4|ipv6``).

    What is read: ``address <ip> [primary|secondary]`` (the primary
    first), ``priority <n>``, and ``shutdown`` / ``no shutdown``: a
    family is down until its block says ``no shutdown`` -- every
    group of HPE's reference design that is in use states it, so a
    group that does not is taken to be down (inferred, not stated
    by HPE in a page read here), and is left out and said
    (:class:`_VrrpRead`).  ``exit`` ends the block; a line that
    begins ``!`` is a comment.  Every other statement (``preempt``,
    ``timers``, ``version``, ``track`` and the like) is named in a
    row by its keyword, and the group is translated without it.
    """
    gid, af = current["vrrp_block"]
    stripped = line.strip()
    if not stripped or stripped.startswith("!"):
        return
    words = stripped.split()
    head = words[0].lower()
    rest = [word.lower() for word in words[1:]]
    group = current["vrrp_groups"][gid]
    if head == "exit" and not rest:
        current["vrrp_block"] = None
        current["vrrp_depth"] = None
        return
    if head == "address" and _vrrp_address(words[1:], af, group):
        return
    if head == "priority" and len(rest) == 1 and _A_VRRP_NUMBER_RE.fullmatch(rest[0]) \
            and int(rest[0]) <= 255:
        group["priority"][af] = int(rest[0])
        return
    if head == "shutdown" and not rest:
        group["up"][af] = False
        return
    if head == "no" and rest == ["shutdown"]:
        group["up"][af] = True
        return
    said = words[:2] if head == "no" and rest else words[:1]
    word = " ".join(said).lower()
    if not all(_A_VRRP_KEYWORD_RE.fullmatch(w.lower()) for w in said):
        word = "a statement"
    current.setdefault("vrrp_unread", []).append(("another", word))


def _vrrp_address(words: list[str], af: str, group: dict) -> bool:
    """Read ``address <ip> [primary|secondary]`` of family *af* into
    *group*.  ``False`` where the words are not such an address (the
    line is then said, not read).  The last ``primary`` a family
    states is its primary, put first when the group is made."""
    if not words or len(words) > 2 or (len(words) == 2 and words[1].lower() not in (
        "primary", "secondary",
    )):
        return False
    try:
        if af == "ipv4":
            ipaddress.IPv4Address(words[0])
        else:
            ipaddress.IPv6Address(words[0])
    except ValueError:
        return False
    address = words[0]
    if len(words) == 2 and words[1].lower() == "primary":
        group["primaries"][af] = address
    # A set beside the list: a list read for every line that adds to
    # it costs the square of its lines.
    if (af, address) not in group["held"]:
        group["held"].add((af, address))
        group["families"][af].append(address)
    return True


#: What a row of :meth:`_VrrpRead.rows` says of each kind it names.
_VRRP_UNREAD: dict[str, str] = {
    "another": (
        "a statement of the VRRP groups of {count} interface(s) ({names}) "
        "is not translated; the group is, without it"
    ),
    "differs": (
        "the ipv4 and ipv6 families of a VRRP group of {count} interface(s) "
        "({names}) state it differently; the tree holds one group, with the "
        "ipv4 family's"
    ),
}


class _VrrpRead:
    """The VRRP groups of a config's interfaces, made when each
    interface is (:meth:`groups`), and what they left out or did not
    read, for ``dropped_tier3_sections``.

    A family of a group is left out, and said in a left-out row, where
    the switch does not run VRRP (no ``router vrrp enable``: every
    switch of HPE's reference design that has a group states it, and
    a group of a switch that does not is taken to back up nothing --
    inferred) or where the family's block is down (``shutdown``, or
    no ``no shutdown``).  A group none of whose families is left is
    not made.  Rows name keywords and interfaces, never a value.
    """

    def __init__(self, on: bool) -> None:
        self.on = on
        self.left_out: list[tuple[str, tuple[str, ...]]] = []
        self._places: dict[str, dict[str, None]] = {}
        self._words: dict[str, dict[str, None]] = {}

    def _note(self, kind: str, word: str, name: str) -> None:
        self._places.setdefault(kind, {})[name] = None
        self._words.setdefault(kind, {})[word] = None

    def groups(self, scratch: dict) -> list[CanonicalVRRPGroup]:
        """The VRRP groups of the interface *scratch*."""
        name = scratch["name"]
        for kind, word in scratch.get("vrrp_unread", ()):
            self._note(kind, word, name)
        made = []
        for gid, group in scratch.get("vrrp_groups", {}).items():
            kept = []
            # ipv4 first: where the families state a setting each
            # their own way, the tree holds the ipv4 family's.
            for af in sorted(group["families"]):
                path = ("interface", name, "vrrp", str(gid), "address-family", af)
                if not self.on:
                    self.left_out.append(("vrrp-off", path))
                elif not group["up"].get(af):
                    self.left_out.append(("disabled-vrrp", path))
                else:
                    kept.append(af)
            if not kept:
                continue
            held = {af: list(group["families"][af]) for af in kept}
            for af, primary in group["primaries"].items():
                if af in held:
                    held[af].remove(primary)
                    held[af].insert(0, primary)
            priorities = [group["priority"].get(af, 100) for af in kept]
            if len(set(priorities)) > 1:
                self._note("differs", "priority", name)
            made.append(CanonicalVRRPGroup(
                group_id=gid,
                virtual_ips=held.get("ipv4", []),
                virtual_ipv6s=held.get("ipv6", []),
                priority=priorities[0],
            ))
        return made

    def rows(self) -> list[str]:
        """One row a kind: the keywords, a few of the interfaces and
        how many there are."""
        rows = []
        for kind, text in _VRRP_UNREAD.items():
            names = list(self._places.get(kind, ()))
            if not names:
                continue
            shown = ", ".join(names[:_NAMED_IN_A_ROW])
            if len(names) > _NAMED_IN_A_ROW:
                shown += ", ..."
            words = a_few_named(list(self._words[kind]))
            rows.append(
                f"interface vrrp address-family {words}: "
                + text.format(count=len(names), names=shown)
            )
        return rows


def _read_the_management_address(current: dict, line: str) -> bool:
    """Read *line* as the management port's address if it is one
    (:data:`_MGMT_STATIC_RE`, under ``interface mgmt``, the port's
    first), and say whether it was.  An ``ip static`` of another
    form, of another interface, or a second one, is not read."""
    sm = _MGMT_STATIC_RE.match(line)
    if sm is None or current["name"].lower() != "mgmt" or current["ipv4"]:
        return False
    length = int(sm.group(2))
    if length > 32 or any(int(octet) > 255 for octet in sm.group(1).split(".")):
        return False
    current["ipv4"].append({"ip": sm.group(1), "prefix_length": length})
    return True


def _first_what_no_reader_takes(
    on_line: Callable[[str, dict], None], not_read: dict[str, dict[str, None]],
) -> Callable[[str, dict], None]:
    """*on_line*, with what no reader takes noted in *not_read* first
    (:func:`_on_what_no_reader_takes`): a ``vrrp`` block's lines go
    with it, and every other line is the interface's."""

    def read(line: str, current: dict) -> None:
        if not _on_what_no_reader_takes(current, line, not_read):
            on_line(line, current)

    return read


def _address_lines() -> AddressLines:
    """With the word AOS-CX has after an address that leaves it as it is."""
    return AddressLines(("tag",))


def _on_an_address_line(line: str, current: dict, stated: AddressLines) -> bool:
    """Read *line* as the interface's IPv4 or IPv6 address, and give
    *stated* the words behind it (:meth:`.._address_lines.AddressLines.read`),
    or as its DHCPv6 client.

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
    own = _IPV6_LINK_LOCAL_RE.match(line)
    if own:
        current["ipv6"].append({
            "ip": own.group(1), "prefix_length": int(own.group(2)), "scope": "link-local",
        })
        return True
    client = _IPV6_DHCP_RE.match(line)
    if client:
        stated.dhcpv6_client(current["name"], taken_back=client.group(1) is not None)
        return True
    m = _IPV6_CIDR_RE.match(line)
    if m is None:
        return False
    if stated.read(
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


def _parse_interfaces(
    raw: str, not_read: dict[str, dict[str, None]] | None = None,
    vrrp: _VrrpRead | None = None, stated: AddressLines | None = None,
    gateways: dict[int, str] | None = None,
) -> list[CanonicalInterface]:
    """Extract ``interface <name>`` stanzas from AOS-CX config text.

    Per interface: description, admin-state (``no shutdown`` / ``shutdown``
    over the type-aware default), mtu, IPv4 (CIDR), IPv6 (CIDR + scope),
    VRF membership (``vrf attach``), the L2 switchport surface (``no
    routing`` + ``vlan access`` / ``vlan trunk``), and LAG membership
    (``lag N``).  ``interface lag N`` IS materialised as a kind-``lag``
    interface (it carries the LAG's switchport config).  ``interface
    vxlan N`` is intercepted and NOT materialised (the VTEP is a VXLAN
    config container — a later phase), mirroring cisco_nxos's ``nve1``
    interception.

    Args:
        raw: The config text.
        not_read: Filled, where given, with the interfaces that state
            what no reader takes, by kind (a key of ``_NOT_READ``):
            a VRRP group, an IPv6 active gateway, a
            ``default-gateway`` that is not the management
            port's, an ``ip static`` that is not the
            management port's address, an ``ip dhcp`` of neither
            it nor a VLAN interface.  The lines of a ``vrrp``
            block are the group's, and are not read as the
            interface's.
        vrrp: Given each interface's VRRP groups to make, and
            filled with what they left out or did not read
            (:class:`_VrrpRead`); where not given, the switch is
            read as running VRRP if it states ``router vrrp
            enable``.
        stated: Given what each interface states of its addresses
            beside those of the tree, and the words behind each address,
            for the records and the rows
            (:class:`.._address_lines.AddressLines`).
        gateways: Filled, where given, with the management port's
            gateway, by its family (:func:`.management_vrf.read_the_gateway`).

    Returns:
        The interfaces, in the order their stanzas open.
    """
    noted: dict[str, dict[str, None]] = {} if not_read is None else not_read
    if stated is None:
        stated = _address_lines()
    if vrrp is None:
        vrrp = _VrrpRead(_ROUTER_VRRP_RE.search(raw) is not None)
    # The MAC every active gateway of the switch is written with.
    switch_mac = _switch_gateway_mac(raw)

    # What each interface states about its trunk, by the name its
    # header writes: a stanza can be met twice, and the list is the
    # interface's.  On AOS-CX a ``vlan trunk`` line is how a trunk is
    # stated.
    trunks = TrunksByName("aruba_aoscx")
    # Up or shut is the interface's too, whichever stanza says it.
    states = UpOrDown()

    def _open(m: re.Match) -> dict | None:
        """Return a fresh scratch for an interface header, or None for the
        ``vxlan`` kind (a later phase).  Returning None leaves the stanza
        open-but-unmaterialised so the scanner skips its body lines —
        mirroring cisco_nxos's ``nve1`` interception."""
        name = _iface_name(m)
        if name.lower().startswith("vxlan "):
            return None
        scratch = _new_iface_scratch(name)
        # Which interface the stanza is of, for ``trunks``: its header
        # line, not the name read from it.
        scratch["trunk_key"] = trunks.key(m.string)
        return scratch

    def _on_line(line: str, current: dict) -> None:
        dm = _DESC_RE.match(line)
        if dm:
            current["description"] = dm.group(1).strip()
            return

        if _on_shutdown_line(states, current["name"], line):
            return

        mm = _MTU_RE.match(line)
        if mm:
            try:
                current["mtu"] = int(mm.group(1))
            except ValueError:
                pass
            return

        mm = _IP_MTU_RE.match(line)
        if mm:
            try:
                current["ip_mtu"] = int(mm.group(1))
            except ValueError:
                pass
            return

        if stated.line(current["name"], line) or _on_an_address_line(line, current, stated):
            return

        vm = _VRF_ATTACH_RE.match(line)
        if vm:
            current["vrf"] = vm.group(1)
            stated.vrf(current["name"], vm.group(1))
            return

        # ``encapsulation dot1q <VLAN-ID>`` on a sub-interface: its
        # 802.1Q tag.  Before this was read, every AOS-CX
        # sub-interface went onto another vendor with no tag, or
        # with its number as its tag.
        if _on_tag_line(current, line):
            return

        # ── Active-gateway anycast (Phase 3) ──
        # The `active-gateway ip mac` line is consumed here (the MAC is
        # harvested at intent level); `active-gateway ip <vip>` sets the
        # SVI's virtual gateway.
        if _on_a_gateway_line(current, line, switch_mac, noted):
            return

        # ── L2 switchport (Phase 2) ──
        if _NO_ROUTING_RE.match(line):
            # The L2 marker; the mode is set by the vlan lines below.
            return
        am = _VLAN_ACCESS_RE.match(line)
        if am:
            current["switchport_mode"] = "access"
            current["access_vlan"] = int(am.group(1))
            return
        tnm = _VLAN_TRUNK_NATIVE_RE.match(line)
        if tnm:
            current["switchport_mode"] = current["switchport_mode"] or "trunk"
            trunks.says_trunk(current["trunk_key"])
            # (With ``tag`` after it or without: the word is on the
            # line that states the id, so a port that has it states
            # its native VLAN, and is owed no default.)
            trunks.native_line(current["trunk_key"])
            if tnm.group(2):
                # Sent tagged: the trunk carries no VLAN untagged.  The
                # id is not kept -- the tree has no field for a native
                # VLAN sent tagged, and none is needed: such a trunk
                # takes only tagged frames and tags what it sends, so
                # the id says nothing its list does not (HPE's
                # sentences, on the vendor reference's VLAN page).
                # What a later ``vlan trunk native N`` without the word
                # does to the tagging is not established.  It is read
                # as leaving the tagging on, because HPE documents the
                # ``no`` form as the way tagging is removed.
                current["trunk_native"] = None
                trunks.native_is_tagged(current["trunk_key"])
            else:
                current["trunk_native"] = int(tnm.group(1))
            return
        tam = _VLAN_TRUNK_ALLOWED_RE.match(line)
        if tam:
            current["switchport_mode"] = current["switchport_mode"] or "trunk"
            val = tam.group(1).strip()
            trunks.says_trunk(current["trunk_key"])
            if val.lower() == "all":
                # 4,094 ids from one word: counted before they are
                # made, as the ids of a range are where it is read.
                charge("vlan_ids", 4094, "vlan trunk allowed all")
                allowed = vlan_id_run(1, 4094)
            else:
                allowed = _parse_vlan_list(val)
            trunks.allowed_is(current["trunk_key"], allowed)
            return

        # ── LAG membership (Phase 2) ── ``lag N`` on a physical port.
        lm = _LAG_MEMBER_RE.match(line)
        if lm:
            current["lag_member_of"] = f"lag {int(lm.group(1))}"
            return

        # Any other indented line (lacp mode / spanning-tree / ...)
        # is deferred — parse-and-ignore.

    # Loop skeleton (open on `interface`, close on dedent, flush at EOF)
    # is the shared codecs/_scanner helper; the vendor regex cascade above
    # stays here, and ``_open`` returning None handles the ``interface
    # vxlan`` interception.  The terminator replicates the former
    # hand-rolled rule exactly: only a non-indented (column-0) line closes
    # a stanza.  Behaviour-identical to the previous loop.
    interfaces = scan_stanzas(
        raw.splitlines(),
        is_header=_IFACE_RE.match,
        open_scratch=_open,
        on_line=_first_what_no_reader_takes(_on_line, noted),
        build=_building(trunks, noted, vrrp, {} if gateways is None else gateways),
        is_terminator=lambda line: bool(line) and not line[0].isspace(),
        one_of=lambda m: one_interface(_iface_name(m)),
        place=("vrrp_depth", "vrrp_block"),
    )
    # A trunk with no ``vlan trunk allowed`` line (``vlan trunk native
    # N`` alone) carries what the platform's trunk carries by default:
    # on AOS-CX every VLAN -- the switch runs ``vlan trunk allowed
    # all`` itself when a native VLAN is defined.  A port that is not
    # a trunk and states no list has none to keep.  And a trunk that
    # states no native VLAN (``vlan trunk allowed`` alone) has the
    # platform's, VLAN 1, where its list holds it: given after the
    # list, and before the ports are put on the VLANs' member lists.
    trunks.settle()
    states.settle(interfaces)
    return interfaces


def _switch_gateway_mac(raw: str) -> str:
    """The MAC the switch's active gateways are written with: the
    first ``active-gateway ip mac``, else the first ``active-gateway
    ipv6 mac``, as colon hex; ``""`` where there is none.  The tree
    holds one MAC for every virtual gateway of a device
    (``anycast_gateway_mac``)."""
    for pattern in (_ACTIVE_GW_MAC_TOP_RE, _ACTIVE_GW_V6_MAC_TOP_RE):
        found = pattern.search(raw)
        if found:
            normalised = _normalise_mac_to_colon_hex(found.group(1))
            if normalised:
                return normalised
    return ""


def _on_a_gateway_mac(
    current: dict, mac: str, switch_mac: str,
    noted: dict[str, dict[str, None]],
) -> None:
    """Note the interface *current* in *noted* if its active-gateway
    MAC *mac* is not the switch's (:func:`_switch_gateway_mac`): the
    tree holds one MAC for every virtual gateway, so another is not
    translated."""
    if _normalise_mac_to_colon_hex(mac) != switch_mac:
        noted.setdefault("active-gateway mac", {})[current["name"]] = None


def _on_a_gateway_line(
    current: dict, line: str, switch_mac: str,
    noted: dict[str, dict[str, None]],
) -> bool:
    """Read *line* of the interface *current* if it is an
    ``active-gateway`` line, and say whether it was: the IPv4 MAC
    (:func:`_on_a_gateway_mac`) and virtual address, or an IPv6 line
    (:func:`_on_an_ipv6_gateway`)."""
    agm = _ACTIVE_GW_MAC_RE.match(line)
    if agm:
        _on_a_gateway_mac(current, agm.group(1), switch_mac, noted)
        return True
    agi = _ACTIVE_GW_IP_RE.match(line)
    if agi:
        current["active_gw_ips"].append(agi.group(1))
        return True
    if _ACTIVE_GW_V6_RE.match(line):
        _on_an_ipv6_gateway(current, line, switch_mac, noted)
        return True
    return False


def _building(
    trunks: TrunksByName, noted: dict[str, dict[str, None]],
    vrrp: _VrrpRead, gateways: dict[int, str],
) -> Callable[[dict], CanonicalInterface]:
    """The build step of :func:`_parse_interfaces`: the interface of
    a stanza's scratch, its trunk kept by *trunks*, an IPv4 active
    gateway that no address of it takes (:func:`_gateways_of_v4`) and
    its IPv6 active gateway where no address of it holds the gateway
    (:func:`_gateway_of_v6`) noted in *noted*, a tunnel noted there
    (:func:`_is_a_tunnel`), its VRRP groups made by *vrrp*, and the
    management port's gateways put into *gateways*."""

    def build(scratch: dict) -> CanonicalInterface:
        iface = _build_canonical_interface(scratch)
        iface.vrrp_groups = vrrp.groups(scratch)
        gateways.update(scratch["gateways"])
        if _is_a_tunnel(scratch["name"]):
            noted.setdefault("tunnel", {})[scratch["name"]] = None
        placed = sum(1 for a in iface.ipv4_addresses if a.virtual_gateway_address)
        if len(scratch.get("active_gw_ips", ())) > placed:
            noted.setdefault("active-gateway ip", {})[scratch["name"]] = None
        if scratch.get("active_gw_ip6") and not any(
            a.virtual_gateway_address for a in iface.ipv6_addresses
        ):
            noted.setdefault("active-gateway ipv6", {})[scratch["name"]] = None
        return trunks.made(scratch["trunk_key"], iface)

    return build


def _is_a_tunnel(name: str) -> bool:
    """Whether *name* is a tunnel's (``interface tunnel <n>``).  Its
    address is read; its mode (``tunnel mode ...``) and its ends
    (``source ip``, ``destination ip``) are not, so the stanza is named
    in a row."""
    return bool(_TUNNEL_NAME_RE.match(name))


def _on_an_ipv6_gateway(
    current: dict, line: str, switch_mac: str,
    noted: dict[str, dict[str, None]],
) -> None:
    """Read an ``active-gateway ipv6`` *line* of the interface
    *current*: its MAC (:func:`_on_a_gateway_mac`), or its virtual
    address, the first only.  A line of another form, an address that
    is not IPv6, or a second address, is noted in *noted*."""
    mac = _ACTIVE_GW_V6_MAC_RE.match(line)
    if mac:
        _on_a_gateway_mac(current, mac.group(1), switch_mac, noted)
        return
    vip = _ACTIVE_GW_V6_IP_RE.match(line)
    if vip and current.get("active_gw_ip6") is None:
        try:
            address = ipaddress.IPv6Address(vip.group(1))
        except ValueError:
            address = None
        if address is not None:
            current["active_gw_ip6"] = str(address)
            return
    noted.setdefault("active-gateway ipv6", {})[current["name"]] = None


def _gateway_of_v6(raw: dict) -> int | None:
    """The index of the IPv6 address of the interface *raw* that its
    active gateway goes on: the first global address whose network
    holds the gateway.  ``None`` where there is no gateway or no such
    address -- the gateway is then not translated, and a row says so
    (:func:`_parse_interfaces`)."""
    vip = raw.get("active_gw_ip6")
    if not vip:
        return None
    gateway = ipaddress.IPv6Address(vip)
    for idx, a in enumerate(raw.get("ipv6", [])):
        if a.get("scope", "global") != "global":
            continue
        try:
            network = ipaddress.IPv6Interface(
                f"{a['ip']}/{a['prefix_length']}"
            ).network
        except ValueError:
            continue
        if gateway in network:
            return idx
    return None


def _gateways_of_v4(raw: dict) -> dict[int, str]:
    """Where each ``active-gateway ip <vip>`` of the interface *raw*
    goes: the index of the first IPv4 address whose network holds it,
    mapped to the gateway.  The tree holds one gateway an address, so a
    second gateway of an address, one no address holds, and a word that
    is not an IPv4 address are left out -- each is then not translated,
    and a row says so (:func:`_building`).

    Up to 0.8.2 the last such line went on the interface's first
    address whatever it was: with a gateway for a secondary address,
    the primary was read with that gateway and the secondary with none.

    An address is found by its network at each prefix length the
    interface has, not by a walk of its addresses for every gateway.
    """
    first_at: dict[ipaddress.IPv4Network, int] = {}
    lengths: set[int] = set()
    for idx, a in enumerate(raw.get("ipv4", [])):
        try:
            network = ipaddress.IPv4Interface(f"{a['ip']}/{a['prefix_length']}").network
        except ValueError:
            continue
        first_at.setdefault(network, idx)
        lengths.add(network.prefixlen)
    placed: dict[int, str] = {}
    for vip in raw.get("active_gw_ips", ()):
        try:
            gateway = ipaddress.IPv4Address(vip)
        except ValueError:
            continue
        held = [
            first_at[net]
            for net in (
                ipaddress.IPv4Network((gateway, length), strict=False)
                for length in lengths
            )
            if net in first_at
        ]
        if held and min(held) not in placed:
            placed[min(held)] = str(gateway)
    return placed


def _build_canonical_interface(raw: dict) -> CanonicalInterface:
    """Convert the parse-time scratch dict into a CanonicalInterface.

    The record is made with no allowed list.  That list is the
    interface's, which another stanza of the same name can state, and
    :func:`_parse_interfaces` gives it when every stanza has been
    read (:class:`.._helpers.TrunksByName`).
    """
    v6_gateway_at = _gateway_of_v6(raw)
    v4_gateways = _gateways_of_v4(raw)
    return CanonicalInterface(
        name=raw["name"],
        description=raw.get("description", ""),
        enabled=raw.get("enabled", True),
        dhcp_client=raw.get("dhcp_client", False),
        interface_type=raw.get("type", ""),
        mtu=raw.get("mtu"),
        # An interface that routes IPv4 with ``mtu`` raised and no
        # ``ip mtu`` sends IP packets of 1500 bytes, not ``mtu``.
        ip_mtu=ip_mtu_read(
            "aruba_aoscx", raw.get("ip_mtu"), raw.get("mtu"),
            ipv4=bool(raw.get("ipv4")),
        ),
        ipv4_addresses=[
            CanonicalIPv4Address(
                ip=a["ip"],
                prefix_length=a["prefix_length"],
                is_secondary=a.get("is_secondary", False),
                # Active-gateway anycast: an `active-gateway ip <vip>`
                # goes on the first address whose network holds it.
                virtual_gateway_address=v4_gateways.get(idx, ""),
            )
            for idx, a in enumerate(raw.get("ipv4", []))
        ],
        ipv6_addresses=[
            CanonicalIPv6Address(
                ip=a["ip"],
                prefix_length=a["prefix_length"],
                scope=a.get("scope", "global"),
                # ``active-gateway ipv6 <vip>``: on the first global
                # address that holds it (_gateway_of_v6).
                virtual_gateway_address=(
                    raw["active_gw_ip6"] if idx == v6_gateway_at else ""
                ),
            )
            for idx, a in enumerate(raw.get("ipv6", []))
        ],
        vrf=raw.get("vrf", ""),
        switchport_mode=raw.get("switchport_mode"),
        access_vlan=raw.get("access_vlan"),
        trunk_native_vlan=raw.get("trunk_native"),
        lag_member_of=raw.get("lag_member_of"),
        dot1q_vlan=raw.get("dot1q_vlan"),
    )


def _parse_lags(raw: str) -> list[CanonicalLAG]:
    """Build :class:`CanonicalLAG` records from AOS-CX config.

    Two signals, either sufficient:
      * an ``interface lag <N>`` stanza declares the LAG exists (and
        carries ``lacp mode active|passive`` — absent means a static
        LAG);
      * a ``lag <N>`` line under a physical port declares that port a
        member of ``lag <N>``.

    Mirrors ``cisco_nxos._parse_lags`` (block-walker over the interface
    stanzas).  The ``multi-chassis`` (VSX MLAG) modifier on the header is
    dropped in v1.
    """
    members_by_lag: dict[str, list[str]] = {}
    once = Uniques()
    mode_by_lag: dict[str, str] = {}
    declared: set[str] = set()
    current_iface: str | None = None
    current_lag: str | None = None  # set when the current stanza is a LAG

    def _note_header(name: str) -> None:
        nonlocal current_lag
        # ``lag 1`` is a LAG; ``lag 1.201`` is a sub-interface of one.
        if _A_LAG_NAME_RE.fullmatch(name):
            # The name a member's ``lag`` line gives it, in whichever case.
            current_lag = name.lower()
            declared.add(current_lag)
        else:
            current_lag = None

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
            current_lag = None
            m = _IFACE_RE.match(line)
            if m:
                current_iface = _iface_name(m)
                _note_header(current_iface)
            continue
        # ``lacp mode`` on the LAG stanza itself.
        if current_lag is not None:
            lcm = _LACP_MODE_RE.match(line)
            if lcm:
                mode_by_lag[current_lag] = lcm.group(1).lower()
            continue
        # ``lag N`` membership on a (non-LAG) port stanza.
        lm = _LAG_MEMBER_RE.match(line)
        if lm:
            lag_name = f"lag {int(lm.group(1))}"
            members = members_by_lag.setdefault(lag_name, [])
            if current_iface:
                once.add(members, current_iface)

    lags: list[CanonicalLAG] = []
    for lag_name in sorted(declared | set(members_by_lag), key=_lag_sort_key):
        lag = CanonicalLAG(
            name=lag_name, members=list(members_by_lag.get(lag_name, [])),
        )
        # AOS-CX LAGs are static unless an explicit ``lacp mode`` is set.
        lag.mode = mode_by_lag.get(lag_name, "static")
        lags.append(lag)
    return lags


def _parse_local_users(raw: str) -> list[CanonicalLocalUser]:
    """Extract ``user <name> group <group> password ciphertext <blob>``.

    AOS-CX uses a named ``group`` (administrators / operators / auditors /
    custom) rather than a numeric privilege; the group → role maps
    directly, and ``administrators`` → privilege 15, everything else → 1
    (lossy — cross-vendor renderers expecting numeric privilege round-trip
    non-admin groups as 1).  The ``ciphertext`` blob is preserved verbatim
    in ``hashed_password`` (it is AES-encrypted with the device key, so it
    is portable only same-device; declared lossy cross-vendor).
    """
    users: list[CanonicalLocalUser] = []
    seen: set[str] = set()
    for m in _USER_RE.finditer(raw):
        name, group, kind, blob = m.group(1), m.group(2), m.group(3), m.group(4)
        if name in seen:
            continue
        seen.add(name)
        users.append(CanonicalLocalUser(
            name=name,
            privilege_level=15 if group.lower() in _AOSCX_ADMIN_GROUPS else 1,
            hashed_password=_stored_secret(kind, blob),
            role=group,
        ))
    return users


def _stored_secret(kind: str, value: str) -> str:
    """The canonical form of ``password <kind> <value>``, by the keyword.

    The shared policy reads a bare value by its SHAPE (``AQB`` is AOS-CX
    ciphertext, a word is a password as typed), and the keyword says what
    the value IS.  Where the two agree the value is kept bare, the form
    every AOS-CX tree has held; where they do not, it is tagged
    ``aoscx:<algorithm>:`` so that the keyword decides.  A committed
    capture whose publisher put a word in place of each ciphertext was
    read as a typed password, and written as one onto every other target
    (``secret 0 <word>`` on IOS-XE): a ciphertext must never be.
    """
    algorithm = "plaintext" if kind.lower() == "plaintext" else "aoscx_encrypted"
    if classify_hash(value)[0] == algorithm:
        return value
    return f"aoscx:{algorithm}:{value}"


def _parse_communities(raw: str) -> Communities:
    """Every ``snmp-server community`` of the text, with what the lines
    of its context say: ``access-level rw`` makes it read-write, and any
    other line of the context (a ``view``, an ``access-list``), or a word
    after the name on its own line, restricts it, and it is not read.

    A context is the indented lines straight after its header; a blank
    line is passed over, and the next line in column 0 ends it.
    """
    communities = Communities(default=False)
    open_name: str | None = None
    for line in ticked(raw.splitlines()):
        if not line.strip():
            continue
        if not line[0].isspace():
            open_name = None
            m = _SNMP_COMMUNITY_RE.match(line)
            if m:
                open_name = m.group(1)
                communities.state(
                    open_name, why=RESTRICTED if m.group(2).strip() else "",
                )
            continue
        if open_name is None:
            continue
        access = _COMMUNITY_ACCESS_RE.match(line)
        if access:
            communities.state(open_name, access.group(1) == "rw")
        else:
            communities.state(open_name, why=RESTRICTED, by=held_by(line.split()))
    return communities


@dataclass
class TrapHosts:
    """The trap hosts of an AOS-CX text (:func:`_parse_trap_hosts`).

    Attributes:
        hosts: Each host read, once, in the order of the text.
        taken: The lines read, as ``str.splitlines`` gives them: any
            other ``snmp-server host`` line is a row of the parse
            (:func:`_rows_for_what_no_reader_takes`).
    """

    hosts: list[CanonicalSNMPTrapHost] = field(default_factory=list)
    taken: set[str] = field(default_factory=set)


def _an_address(word: str) -> bool:
    """Whether *word* is an IPv4 or IPv6 address that names a host."""
    try:
        return not ipaddress.ip_address(word).is_unspecified
    except ValueError:
        return False


def _parse_trap_hosts(raw: str) -> TrapHosts:
    """The trap hosts the ``snmp-server host`` lines of *raw* state.

    A ``trap`` line of ``version v1`` or ``version v2c`` that names its
    community is a host sent that community; a ``trap`` line of
    ``version v3`` names the user its notifications are sent as, and
    states no level: the switch admits a user at the level of its own
    keys (``snmpv3 security-level``, which admits by default only a user
    with authentication and privacy, and disables any other), so the
    host is sent at the level of the user's keys -- ``priv`` where the
    user has a privacy protocol, ``auth`` where it has authentication
    alone.  The parser does not read ``snmpv3 security-level``, for the
    host as for the user.  A host the tree cannot hold whole is not read,
    and its line is a row of the parse: one that names a port or a VRF
    (the tree holds neither), a v1 / v2c line that names no community
    (what the switch sends then is not established), a v3 line whose
    user no ``snmpv3 user`` line of the text states, an address that is
    not an IP address, and an ``inform`` line of any version but
    ``v2c``.  An ``inform version v2c`` line is a host sent informs
    (``notification``), which the host acknowledges and the switch
    sends again until it does; an SNMPv3 inform is sent as a user of
    the receiver's engine, which the tree does not hold, so a ``v3``
    inform line is a row.

    Up to 0.8.2 every ``snmp-server host`` line was a row.
    """
    levels: dict[str, str] = {}
    for m in ticked(_SNMPV3_USER_RE.finditer(raw)):
        levels.setdefault(m.group(1), "priv" if m.group(5) else "auth")
    read = TrapHosts()
    seen: set[tuple[str, str, str, str]] = set()
    for m in ticked(_SNMP_HOST_RE.finditer(raw)):
        address, kind, version, keyword, value = m.groups()
        kind, version, keyword = kind.lower(), version.lower(), keyword.lower()
        if not _an_address(address) or (
            kind == "inform" and version != "v2c"
        ):
            continue
        if version == "v3":
            if keyword != "user" or value not in levels:
                continue
            host = CanonicalSNMPTrapHost(
                address=address, v3_user=value, security_level=levels[value],
            )
        else:
            if keyword != "community":
                continue
            host = CanonicalSNMPTrapHost(
                address=address, community=value, notification=kind,
            )
        read.taken.add(_line_at(raw, m.start()))
        key = (
            host.address, host.community or host.v3_user,
            host.security_level, host.notification,
        )
        if key not in seen:
            seen.add(key)
            read.hosts.append(host)
    return read


#: Why a community of an agent enabled only on VRFs other than
#: ``default`` is not read, as its row of ``snmp-server community``
#: says it.
_ANSWERED_IN_ANOTHER_VRF = (
    "answered only in the VRFs the SNMP agent is enabled on (snmp-server "
    "vrf <name>), none of them default: the tree holds no agent's VRF, "
    "and every output answers a community in the global table"
)

#: The kind of :func:`netcanon.migration._tier3_detection.left_out_rows`
#: a community, an SNMPv3 user or a trap host of a switch whose agent
#: is enabled on no VRF is left out as.
_SNMP_OFF = "snmp-off"


def _parse_snmp(
    raw: str, trap_hosts: TrapHosts | None = None,
) -> tuple[CanonicalSNMP | None, list[str]]:
    """Extract SNMP config from AOS-CX text (v2c communities + v3 USM).

    AOS-CX diverges from NX-OS: ``snmp-server system-location`` /
    ``system-contact`` (not ``location`` / ``contact``), and a ``snmpv3
    user`` block whose auth / priv keys are ``<ciphertext|plaintext>
    <blob>``.  The auth protocol is lower-cased; the privacy cipher is
    lower-cased too (``des`` / ``aes``).  The trap hosts are
    :func:`_parse_trap_hosts`.  The communities are
    :func:`_parse_communities`.

    The SNMP agent is enabled on the VRFs ``snmp-server vrf`` names
    (:data:`_SNMP_VRF_RE`), and on none where no line names one.  The
    tree holds no agent's VRF, and every output answers a community or
    a user, and sends a trap, in the global table, so:

    * where a line names ``default``, the communities, the users and
      the trap hosts are read;
    * where the lines name only other VRFs, none of them is read, and
      a row counts each (as VyOS's ``service snmp vrf``);
    * where no line names a VRF, the switch answers no one and sends
      nothing: each is a statement it holds and does not run, left
      out and said in a row of its own (kind ``snmp-off``).

    A switch that accepts SNMPv3 messages only answers no community:
    each is left out, and counted in their row (:func:`_accepts_v3_only`).

    The location and the contact are read in each case.  Up to 0.8.2
    the lines were passed over, and an agent enabled on no VRF was
    written as one that answers.

    Args:
        raw: The text.
        trap_hosts: Its trap hosts, as :func:`_parse_trap_hosts` reads
            them; read here where not given.

    Returns:
        The SNMP record, or ``None`` when no SNMP lines are present so
        the tree doesn't carry an empty stub; and the rows for the
        communities left out.
    """
    if trap_hosts is None:
        trap_hosts = _parse_trap_hosts(raw)
    communities = _parse_communities(raw)
    if _accepts_v3_only(raw):
        communities.set_aside(ANSWERED_IN_V3_ONLY)
    rows = communities.rows("snmp-server community")
    read = communities.read()
    location_m = _SNMP_LOCATION_RE.search(raw)
    contact_m = _SNMP_CONTACT_RE.search(raw)
    v3_matches = list(_SNMPV3_USER_RE.finditer(raw))
    if not (read or location_m or contact_m or v3_matches or trap_hosts.hosts):
        return None, rows
    vrfs = _snmp_vrfs(raw)
    hosts = trap_hosts.hosts
    left_out: list[tuple[str, tuple[str, ...]]] = []
    if vrfs and DEFAULT_VRF not in vrfs:
        communities.set_aside(_ANSWERED_IN_ANOTHER_VRF)
        rows = communities.rows("snmp-server community")
        read = []
    elif not vrfs:
        left_out = [(_SNMP_OFF, ("snmp-server", "community"))] * len(read)
        read = []
    snmp = CanonicalSNMP(communities=read, trap_hosts=hosts)
    if location_m:
        snmp.location = location_m.group(1).strip().strip('"')
    if contact_m:
        snmp.contact = contact_m.group(1).strip().strip('"')
    from ..._usm_keys import CIPHERTEXT, PLAINTEXT  # lazy: policy module

    def _kind(marker: str | None) -> str:
        """``plaintext`` is a passphrase this switch will encrypt itself;
        ``ciphertext`` is a blob already encrypted under ITS device key."""
        if not marker:
            return ""
        return PLAINTEXT if marker.lower() == "plaintext" else CIPHERTEXT

    # A user given a view reads that view, which the tree cannot say.
    viewed = {m.group(1) for m in ticked(_SNMPV3_USER_VIEW_RE.finditer(raw))}
    for m in v3_matches:
        name, auth_p, auth_mark, auth_pw, priv_p, priv_mark, priv_pw, level = m.groups()
        snmp.v3_users.append(CanonicalSNMPv3User(
            name=name,
            group_access=(
                "" if name in viewed
                else _V3_GRANT_OF_LEVEL.get((level or "").lower(), "")
            ),
            auth_protocol=(auth_p or "").lower(),
            auth_passphrase=auth_pw or "",
            auth_kind=_kind(auth_mark),
            priv_protocol=(priv_p or "").lower(),
            priv_passphrase=priv_pw or "",
            priv_kind=_kind(priv_mark),
        ))
    if DEFAULT_VRF not in vrfs:
        users, hosts = len(snmp.v3_users), len(snmp.trap_hosts)
        if vrfs and (users or hosts):
            rows.append(
                f"snmp-server vrf: {hosts} trap host(s) and {users} "
                "SNMPv3 user(s) of an SNMP agent enabled only on VRFs "
                "other than default (snmp-server vrf <name>): the tree "
                "holds no agent's VRF, and every output answers a user "
                "and sends a trap in the global table; not translated"
            )
        elif not vrfs:
            left_out += [(_SNMP_OFF, ("snmpv3", "user"))] * users
            left_out += [(_SNMP_OFF, ("snmp-server", "host"))] * hosts
        snmp.v3_users, snmp.trap_hosts = [], []
        rows += left_out_rows(left_out, rest=_SNMP_OFF)
        if not (snmp.location or snmp.contact):
            return None, rows
    return snmp, rows


def _parse_vlans(raw: str) -> VlanStanzas:
    """Extract VLAN definitions from AOS-CX config text.

    A ``vlan 101`` line, or one of several VLANs (``vlan 2-4,6``),
    optionally followed by indented ``name`` / ``description``
    sub-commands, which are said of each VLAN the line names.  De-
    duplicated by id, preserving first-seen order.
    """
    vlans = VlanStanzas()
    for line in ticked(raw.splitlines()):
        if vlans.opens_several(line):
            continue
        if _VLAN_TOP_RE.match(line):
            vid = _vlan_declared(line)
            vlans.open(*(() if vid is None else (vid,)))
            continue
        if vlans.is_open:
            nm = _VLAN_NAME_RE.match(line)
            dm = _VLAN_DESC_RE.match(line)
            if nm:
                vlans.says("name", nm.group(1).strip())
            elif dm:
                vlans.says("description", dm.group(1).strip())
            # Any non-indented line closes the stanza.
            elif line and not line[0].isspace():
                vlans.close()
            else:
                vlans.service_line(line)
    vlans.close()
    return vlans


def _synthesize_vlans_from_svis(intent: CanonicalIntent) -> None:
    """Derive VLAN records from ``interface vlan <N>`` SVIs.

    Mirrors ``cisco_nxos._synthesize_vlans_from_svis``: an SVI whose VLAN
    has no top-level ``vlan`` stanza still implies the VLAN exists (and
    carries its L3 config), so create / merge a record.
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


def _route_tail(rest: str) -> tuple[int, str]:
    """The distance and the VRF of a route, from the words after its next hop.

    HPE documents ``distance <1-255>`` and ``vrf <name>`` there ("If no
    VRF name is specified, the route is applied to the default VRF"),
    and the switch prints a route of a VRF ``ip route <dest> <gw> vrf
    <name>``.  A bare number right after the next hop is read as the
    distance too, as it always was (the form this codec's renderer
    wrote up to 0.7.7; no AOS-CX printout or guide shows it).  ``vrf
    default`` is the global table.  A word this does not know is
    passed over, as the rest of the line always was.

    Args:
        rest: The line after the next hop (and its gateway, if two).

    Returns:
        The distance (``0`` where none is stated) and the VRF (``""``
        for the global table).
    """
    distance = 0
    vrf = ""
    words = iter(rest.split())
    for n, word in enumerate(words):
        if n == 0 and _ROUTE_DISTANCE_RE.fullmatch(word):
            distance = int(word)
            continue
        takes = _ROUTE_TAIL_WORDS.get(word.lower())
        if not takes:
            continue
        value = next(words, "")
        if word.lower() == "distance" and _ROUTE_DISTANCE_RE.fullmatch(value):
            distance = int(value)
        elif word.lower() == "vrf":
            vrf = "" if value.lower() == "default" else value
    return distance, vrf


def _spaced_next_hop(
    word: str, gateway: str | None, rest: str, address: re.Pattern[str],
) -> tuple[str, str | None, str]:
    """A route's next hop as one name, where the line writes it apart.

    *word* is the first word where the next hop goes, *gateway* the
    address the route pattern read after it (or ``None``) and *rest*
    the line after both.  A word of :data:`_SPACED_TYPES` followed by
    its number is the interface the stanza ``interface <word> <n>``
    names, and an address after the number is the route's gateway.
    Anything else -- a name written joined (``vlan10``) among it, which
    is the name the stanza ``interface vlan10`` makes -- is returned as
    it came.

    Args:
        word: The first word where the next hop goes.
        gateway: The address the route pattern read after *word*.
        rest: The line after *word* (and *gateway*).
        address: What an address of the route's family is.

    Returns:
        The next hop, the gateway and the rest of the line.
    """
    if gateway is not None or word.lower() not in _SPACED_TYPES:
        return word, gateway, rest
    words = rest.split(None, 2)
    if not words or not _TYPE_NUMBER_RE.fullmatch(words[0]):
        return word, gateway, rest
    name = f"{word} {words[0]}"
    if len(words) > 1 and address.fullmatch(words[1]):
        return name, words[1], words[2] if len(words) > 2 else ""
    return name, None, " ".join(words[1:])


def _parse_static_routes(
    raw: str, not_held: dict[str, set[str]] | None = None,
) -> list[CanonicalStaticRoute]:
    """Extract top-level ``ip route`` / ``ipv6 route`` lines from AOS-CX text.

    AOS-CX form: ``ip route <dest>/<prefix> <gw> [<dist>] [vrf <name>]``.
    The distance (a bare number, or ``distance <n>``) maps to
    :attr:`CanonicalStaticRoute.metric` and the VRF to
    :attr:`CanonicalStaticRoute.vrf` (:func:`_route_tail`).  A next-hop
    that parses as an IPv4 address becomes ``gateway``; otherwise it's
    an egress ``interface``, read whole where its type and number are
    written apart (``loopback 77``; :func:`_spaced_next_hop`).

    A word where the next hop goes is not always a next hop.  A route
    of ``nullroute`` is the tree's route that discards, out of
    :data:`~netcanon.migration.canonical.intent.DISCARD_HOP`.  A route
    of ``reject``, which answers with an ICMP error, and one whose next
    hop is a word of :data:`_ROUTE_TAIL_WORDS` (it states none) are
    left out, as is a route line neither pattern
    reads: each is counted on *not_held* under its kind, once for its
    destination and VRF (an unread line, once for its text)
    (:func:`_routes_not_held_rows`).  Up to 0.7.7 such a word was the
    route's interface, and an unread line was dropped unsaid.

    Args:
        raw: The config text.
        not_held: Filled, where given, with the routes left out, a
            set of keys for each kind of :data:`_ROUTES_NOT_HELD`.

    Returns:
        The routes the tree holds.
    """
    if not_held is None:
        not_held = {kind: set() for kind in _ROUTES_NOT_HELD}
    routes: list[CanonicalStaticRoute] = []
    for line in ticked(raw.splitlines()):
        m6 = _STATIC_ROUTE_V6_RE.match(line)
        if m6:
            dest, gw_or_iface, gw2, rest = m6.groups()
            gw_or_iface, gw2, rest = _spaced_next_hop(
                gw_or_iface, gw2, rest, _IPV6_WORD_RE,
            )
            metric, vrf = _route_tail(rest)
            kind = _not_a_next_hop(gw_or_iface, gw2)
            if kind:
                not_held[kind].add(f"{dest} {vrf}")
                continue
            gateway = ""
            iface = ""
            if gw2:
                # Two-token ``<iface> <v6-gateway>`` (HEAD-review L1-9).
                iface = gw_or_iface
                gateway = gw2
            else:
                try:
                    ipaddress.IPv6Address(gw_or_iface)
                    gateway = gw_or_iface
                except ipaddress.AddressValueError:
                    iface = _next_hop_interface(gw_or_iface)
            routes.append(CanonicalStaticRoute(
                destination=dest,  # already <prefix>/<len>
                gateway=gateway,
                interface=iface,
                metric=metric,
                vrf=vrf,
            ))
            continue
        m = _STATIC_ROUTE_RE.match(line)
        if not m:
            if _ROUTE_LINE_RE.match(line):
                not_held["unread"].add(line.strip())
            continue
        dest_ip, prefix, gw_or_iface, gw2, rest = m.groups()
        gw_or_iface, gw2, rest = _spaced_next_hop(
            gw_or_iface, gw2, rest, _IPV4_WORD_RE,
        )
        metric, vrf = _route_tail(rest)
        kind = _not_a_next_hop(gw_or_iface, gw2)
        if kind:
            not_held[kind].add(f"{dest_ip}/{prefix} {vrf}")
            continue
        gateway = ""
        iface = ""
        if gw2:
            # Two-token ``<iface> <gateway>``: gw_or_iface is the egress
            # interface, gw2 the forwarding address (HEAD-review L1-9).
            iface = gw_or_iface
            gateway = gw2
        else:
            try:
                ipaddress.IPv4Address(gw_or_iface)
                gateway = gw_or_iface
            except ipaddress.AddressValueError:
                iface = _next_hop_interface(gw_or_iface)
        routes.append(CanonicalStaticRoute(
            destination=f"{dest_ip}/{prefix}",
            gateway=gateway,
            interface=iface,
            metric=metric,
            vrf=vrf,
        ))
    return routes


def _not_a_next_hop(word: str, then: str | None) -> str:
    """The kind of :data:`_ROUTES_NOT_HELD` of a route whose next hop
    is *word*, followed by the address *then* (or none), or ``""``
    where *word* is a next hop -- ``nullroute`` alone among them, the
    route that discards (:func:`_next_hop_interface`).  ``nullroute``
    with an address after it is in no form HPE documents, and states
    no next hop the tree can hold."""
    low = word.lower()
    if low == _SILENT_DISCARD:
        return "no_next_hop" if then else ""
    if low == _REJECT:
        return "discard"
    if low in _ROUTE_TAIL_WORDS:
        return "no_next_hop"
    return ""


def _next_hop_interface(word: str) -> str:
    """The tree's interface for a next hop that is no address:
    :data:`~netcanon.migration.canonical.intent.DISCARD_HOP` for
    ``nullroute``, otherwise the name as read."""
    return DISCARD_HOP if word.lower() == _SILENT_DISCARD else word


def _not_read_rows(not_read: dict[str, dict[str, None]]) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for what
    :func:`_parse_interfaces` found and no reader takes: one a kind,
    naming the first few interfaces and counting them all, never a
    value.  Each is in force on the switch, so the row is a section,
    not a statement left out, and one for an address holds the job."""
    rows = []
    for kind, text in _NOT_READ.items():
        names = list(not_read.get(kind, ()))
        if not names:
            continue
        shown = ", ".join(names[:_NAMED_IN_A_ROW])
        if len(names) > _NAMED_IN_A_ROW:
            shown += ", ..."
        row = f"interface {kind}: " + text.format(count=len(names), names=shown)
        rows.append(row_that_holds_the_job(row) if kind in _LEAVES_NO_ADDRESS else row)
    return rows


def _routes_not_held_rows(not_held: dict[str, set[str]]) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for the routes
    :func:`_parse_static_routes` left out: one a kind, counted, never
    a destination, a VRF or a line.  Each is in force on the switch, so
    the row is a section, not a statement left out, and it holds the
    job."""
    return [
        row_that_holds_the_job(f"ip route: {len(not_held[kind])} {text}")
        for kind, text in _ROUTES_NOT_HELD.items()
        if not_held.get(kind)
    ]


@dataclass
class _Vni:
    """One ``vni <N>`` sub-block of a VTEP, as read."""

    vlan: int | None = None
    routing: bool = False
    vrf: str = ""
    #: The ``vtep-peer`` addresses, in the order read, each once.
    peers: dict[str, None] = field(default_factory=dict)


@dataclass
class _Vtep:
    """One ``interface vxlan <N>``, as read: every stanza of it."""

    name: str
    #: The white space before the own lines of the stanza that is open.
    depth: str | None = None
    up: bool = False
    source: str = ""
    vnis: dict[int, _Vni] = field(default_factory=dict)
    #: Lines of the stanza that are not read.
    unread: int = 0


def _read_a_vni_line(vni: _Vni, line: str, depth: str | None) -> bool:
    """Read *line*, a line after ``vni <N>``, into *vni*; whether it was
    one of its lines (``vlan``, ``routing``, ``vrf``, ``vtep-peer``),
    which are deeper than the VTEP's own (*depth*), ``vlan`` aside as
    before.  A ``vtep-peer`` whose address is not an IPv4 address is
    not one of them."""
    vmap = _VXLAN_VLAN_MAP_RE.match(line)
    if vmap:
        vni.vlan = int(vmap.group(1))
        return True
    if line[: len(line) - len(line.lstrip())] == depth:
        return False
    routing = _VXLAN_ROUTING_RE.match(line)
    if routing:
        vni.routing = routing.group(1) is None
        return True
    vrf = _VXLAN_VNI_VRF_RE.match(line)
    if vrf:
        vni.vrf = vrf.group(1)
        return True
    peer = _VXLAN_VTEP_PEER_RE.match(line)
    if peer:
        try:
            address = str(ipaddress.IPv4Address(peer.group(1)))
        except ValueError:
            return False
        vni.peers[address] = None
        return True
    return False


def _take_a_vni(
    number: int, vni: _Vni, vlan_by_vni: dict[int, int], l3_by_vrf: dict[str, int],
) -> str:
    """Put the ``vni <number>`` sub-block *vni* into *vlan_by_vni* (an L2
    VNI) or *l3_by_vrf* (an L3 VNI); the kind of row of
    :data:`_VTEP_NOT_READ` it is counted in, or ``""``."""
    if vni.vlan is not None:
        vlan_by_vni[number] = vni.vlan
        return "vlan and routing" if vni.routing or vni.vrf else ""
    if not vni.routing:
        # A bare ``vni`` binds nothing.
        return "no routing" if vni.vrf else ""
    if not vni.vrf:
        return "default"
    if vni.vrf in l3_by_vrf:
        return "a second"
    l3_by_vrf[vni.vrf] = number
    return ""


def _parse_vxlan(
    raw: str,
) -> tuple[
    list[CanonicalVxlan], list[tuple[str, list[str]]], dict[str, int], list[str],
]:
    """Build :class:`CanonicalVxlan` records from the AOS-CX VTEP stanza.

    Scans every ``interface vxlan <N>`` block (a VXLAN config container —
    NOT a real interface, mirroring NX-OS ``nve1``) for the switch-level
    ``source ip <X>`` and the per-VNI ``vni <VNI>`` sub-blocks, each of
    which carries a nested ``vlan <VLAN>`` giving the L2 VLAN↔VNI binding.
    The source IP is broadcast onto every record (the per-switch
    :class:`CanonicalVxlan` convention) in ``source_interface`` — AOS-CX
    states the VTEP source as an IPv4 address rather than an interface
    name, so the opaque field carries the address verbatim for the
    same-vendor round-trip.

    A ``vni`` with no ``vlan`` child and with ``routing`` and ``vrf
    <name>`` is the L3 VNI of that VRF (returned by VRF, for
    :func:`_give_l3_vnis`); one with ``routing`` and no ``vrf`` is the
    default VRF's, which the tree has no record for, and is counted in
    a row, as is a ``vni`` that names a VRF with no ``routing`` (HPE:
    ``vrf`` changes the VRF of an L3 VNI "after symmetric routing is
    activated using the routing command"), one that holds a VLAN and
    routing (read as the VLAN's), a second L3 VNI of one VRF, and any
    other line of the stanza.  Records are returned sorted by
    ``vlan_id`` so the order is canonical (the real-capture round-trip compares ``vxlan_vnis`` by
    list equality, without re-sorting).

    The stanzas of one VTEP are read as one, as those of every other
    interface are (:func:`.._one_interface.one_interface`).

    A VTEP is down unless a stanza says ``no shutdown`` at its own
    depth (the last state line wins), as every port, LAG and
    ``interface mgmt`` is (:func:`_default_enabled`).  A VTEP that is
    down carries none of its VNIs: its records are left out, and
    the stanza is returned for a ``shutdown:`` row.  Up to 0.7.7 the
    state was not read, and the VNIs of a shut VTEP were written
    onto every target, onto AOS-CX under ``no shutdown``.

    The ``vtep-peer`` lines of an L2 VNI are its ``flood_list``, in
    the order read; those of a VNI that binds no VLAN (HPE: the VNI
    of a peer "must not have routing enabled") are counted in a
    row.

    Returns:
        The records; ``("shutdown", path)`` for each VTEP left out
        (:func:`netcanon.migration._tier3_detection.left_out_row`); the
        L3 VNI of each VRF that has one; and the ``interface vxlan:``
        rows, for the VTEPs that are up.
    """
    vteps: dict[str, _Vtep] = {}
    vtep: _Vtep | None = None
    current_vni: _Vni | None = None

    for line in ticked(raw.splitlines()):
        im = _IFACE_RE.match(line)
        if im:
            name = _iface_name(im)
            vtep = None
            if name.lower().startswith("vxlan "):
                # A stanza met again goes on with the VTEP it opened.
                vtep = vteps.setdefault(one_interface(name), _Vtep(name))
                vtep.depth = None
            current_vni = None
            continue
        if line and not line[0].isspace():
            vtep = None
            current_vni = None
            continue
        if vtep is None or not line.strip():
            continue
        if vtep.depth is None:
            vtep.depth = line[: len(line) - len(line.lstrip())]

        state = _VXLAN_STATE_RE.match(line)
        if state:
            if state.group(1) == vtep.depth:
                vtep.up = state.group(2) is not None
            continue
        sm = _VXLAN_SOURCE_IP_RE.match(line)
        if sm:
            vtep.source = sm.group(1)
            continue
        vnim = _VXLAN_VNI_RE.match(line)
        if vnim:
            current_vni = vtep.vnis.setdefault(int(vnim.group(1)), _Vni())
            continue
        if line.lstrip().startswith("!"):
            continue
        if current_vni is None or not _read_a_vni_line(current_vni, line, vtep.depth):
            vtep.unread += 1

    source_ip = ""
    vlan_by_vni: dict[int, int] = {}
    peers_by_vni: dict[int, list[str]] = {}
    l3_by_vrf: dict[str, int] = {}
    not_read: dict[str, int] = {}
    left_out: list[tuple[str, list[str]]] = []
    for vtep in ticked(vteps.values()):
        if not vtep.up:
            left_out.append(("shutdown", ["interface", *vtep.name.split()]))
            continue
        source_ip = vtep.source or source_ip
        if vtep.unread:
            not_read["lines"] = not_read.get("lines", 0) + vtep.unread
        for number, vni in ticked(vtep.vnis.items()):
            kind = _take_a_vni(number, vni, vlan_by_vni, l3_by_vrf)
            if kind:
                not_read[kind] = not_read.get(kind, 0) + 1
            if vni.vlan is not None:
                peers_by_vni[number] = list(vni.peers)
            elif vni.peers:
                not_read["peers of no VLAN"] = (
                    not_read.get("peers of no VLAN", 0) + len(vni.peers)
                )

    records = [
        CanonicalVxlan(
            vlan_id=vlan, vni=vni, source_address=source_ip,
            flood_list=peers_by_vni.get(vni, []),
        )
        for vni, vlan in vlan_by_vni.items()
    ]
    records.sort(key=lambda r: r.vlan_id)
    rows = [
        "interface vxlan: " + text.format(count=not_read[kind])
        for kind, text in _VTEP_NOT_READ.items()
        if not_read.get(kind)
    ]
    return records, left_out, l3_by_vrf, rows
