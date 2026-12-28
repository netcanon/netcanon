"""
Parse path for Arista EOS CLI (``show running-config`` form).

Public functions: :func:`parse_intent` — raw text in,
:class:`CanonicalIntent` out; and :func:`without_bodies` — the text with
every body that runs to an ``EOF`` line (a banner, a comment, RCF code,
a script, a certificate and its key) emptied, which every reader of the
parse is given (the codec's Tier-3 rows among them; the probe reads the
text as it came).  A text with no indentation is refused before any
reader runs (:func:`_refuse_a_flat_text`).

Handles standard interfaces, VLANs, VRFs (``vrf instance`` form),
EVPN MAC-VRFs (``router bgp / vlan N`` form), VXLAN (interface
``Vxlan1`` with ``source-interface`` + ``udp-port`` + vlan/vrf VNIs),
IPv4 + IPv6 addresses (with global / link-local scope classification +
``secondary`` trailer preservation), the DHCP server's subnets
(``dhcp server [vrf <name>]`` and an interface's ``dhcp server ipv4``:
:mod:`.dhcp_pools`), RADIUS servers (``radius-server host`` one-liner with
``auth-port`` / ``acct-port`` / ``key`` modifiers), SNMP (community /
location / contact / trap-host / v3 USM users), local users, static
routes, **classic VRRP groups** (modern multi-line + legacy single-
line forms; ``ipv4 / priority / preempt / track / tracked-object /
timers / description / mac-address / authentication-md5 /
authentication-text``, a tracking decrement of 1 through 255; any
other ``vrrp`` statement is said in a row, :func:`_vrrp_rows`), and
**VARP anycast-gateway** (``ip address virtual X/Y [secondary]`` and
``ipv6 address virtual``; system-wide ``ip virtual-router
mac-address`` populates :attr:`CanonicalIntent.anycast_gateway_mac`),
and the classic VARP gateway beside an interface's own address
(``ip virtual-router address`` / ``ipv6 virtual-router address``,
:func:`_bind_virtual_router_addresses`).
A line in column 0 that none of these readers takes is a row of
``dropped_tier3_sections`` (:func:`_rows_for_what_no_reader_takes`):
``ip address virtual source-nat ...`` (VRF-leaked traffic) is the row
``ip address``, ``router bgp`` -- read only for what it says of a VRF
and of an EVPN VLAN -- the row ``router bgp``.

Extracted verbatim from ``codec.py`` during the parse/render split;
behaviour is identical to the prior in-class implementation.  The
codec module's ``parse()`` method is now a one-line delegator to
:func:`parse_intent`.

Internal helpers (``_parse_stanzas``, ``_parse_router_bgp``,
``_apply_iface_subcommand``, ``_infer_iface_type``,
``_expand_vlan_list``) and the module-level regex constants
(``_HOSTNAME_RE`` etc.) live here because they are parse-only.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import sys
from collections.abc import Callable
from typing import Any, NamedTuple

from ..._radius_secrets import EOS_ENVELOPE
from ..._routing_instances import name_vlan_instances
from ..._tier3_detection import (
    is_an_iosxe_cli_section_line,
    left_out_rows,
    unread_top_level_rows,
)
from ..._time_zones import unread_zone_row, zone_name
from ...canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalLAG,
    CanonicalLocalUser,
    CanonicalRADIUSServer,
    CanonicalRoutingInstance,
    CanonicalSNMP,
    CanonicalSNMPCommunity,
    CanonicalSNMPTrapHost,
    CanonicalSNMPv3User,
    CanonicalStaticRoute,
    CanonicalVlan,
    CanonicalVRRPGroup,
    CanonicalVxlan,
)
from ...limits import charge, ticked
from .._helpers import (
    VLAN_IDS,
    VRRP_VERSION_NOT_STATED,
    Communities,
    GrowingIndex,
    ModesNotHeld,
    Tags,
    TrunksByName,
    Uniques,
    a_mode_read,
    a_tag,
    community_access,
    held_by,
    host_line_trap_host,
    keyword_stanza_rows,
    merge_trunk_allowed,
    next_hop_elsewhere_rows,
    one_interface_named,
    server_elsewhere_rows,
    spaced_port_name,
    tags_every_native_vlan,
    tags_its_native_vlan,
    v3_groups_of,
    vrf_named,
    vtep_source_by_its_interface,
    without_stanzas_of_no_one_interface,
    without_unread_tags,
)
from .._input_shape import detect_input_shape
from .._scanner import LINE_END_MESSAGE, first_flat_stanza, scan_stanzas
from .._snmp_reach import (
    ANSWERED_IN_ANOTHER_VRF,
    LISTED_WITH_THE_AGENT,
    agent_in_another_vrf,
    agent_off,
    every_user_left_out,
    may_be_off_rows,
    says_nothing,
)
from .._unnumbered import Unnumbered
from ..base import ParseError
from . import port_names as _port_names
from .dhcp_pools import IP_DHCP_POOL_RE, SERVER_HEADER_RE, pools_of, read_dhcp

logger = logging.getLogger(__name__)

# ``channel-group N mode active|passive|on`` → canonical LAG mode.  ``on`` is
# a static (non-LACP) bundle, canonicalised to "static"; an unknown token
# falls back to the LAG default "active".  Mirrors
# ``cisco_nxos._NXOS_LAG_MODE_MAP`` so the mode round-trips (audit bb47f21
# T0-1: the Arista parser used to discard this token and hard-code "active").
_LAG_MODE_MAP = {"active": "active", "passive": "passive", "on": "static"}


# ---------------------------------------------------------------------------
# Regex patterns — module-level so they compile once per import.
# ---------------------------------------------------------------------------

_HOSTNAME_RE = re.compile(r"^hostname[^\S\n]+(\S+)[^\S\n]*$", re.MULTILINE)
#: ``role <name>`` in column 0: a role the config defines.
#: Names only: the stanza is a Tier-3 row as before, and what the
#: role grants is not read (``CanonicalIntent.roles_defined``).
_ROLE_RE = re.compile(r"^role[^\S\n]+(\S+)", re.MULTILINE)
#: ``clock timezone <name>``: EOS takes a zone by its name in the tz
#: database (``clock timezone US/Pacific``; Arista, "System Clock and
#: Time Protocols", in ``docs/vendor-references/``).  The value is group
#: 1, read by :func:`netcanon.migration._time_zones.zone_name`.
_CLOCK_TIMEZONE_RE = re.compile(
    r"^clock[^\S\n]+timezone[^\S\n]+(\S+)[^\S\n]*$", re.MULTILINE,
)
#: ``ip name-server [vrf <name>] <address>``: the VRF is group 1, the
#: server group 2.
_DNS_SERVER_RE = re.compile(
    r"^ip name-server[^\S\n]+(?:vrf[^\S\n]+(\S+)[^\S\n]+)?(\S+)[^\S\n]*$",
    re.MULTILINE,
)
_DNS_DOMAIN_RE = re.compile(r"^dns domain[^\S\n]+(\S+)[^\S\n]*$", re.MULTILINE)
#: ``ntp server [vrf <name>] <host>``: the VRF is group 1, the server
#: group 2.
_NTP_SERVER_RE = re.compile(
    r"^ntp server[^\S\n]+(?:vrf[^\S\n]+(\S+)[^\S\n]+)?(\S+)",
    re.MULTILINE,
)
#: The word EOS writes before the VRF a server is reached in, and the
#: name of its global table: ``ip name-server vrf default <address>``
#: is how EOS prints a resolver of the default VRF (Arista, "Managing
#: the Switch Name").  A server of any other VRF is in no output
#: (:func:`parse_intent`, ``server_elsewhere_rows``).
_VRF_WORDS = frozenset({"vrf"})
_DEFAULT_VRF = "default"
# Syslog destinations.  EOS spells these ``logging host <ip>`` /
# ``logging vrf <name> host <ip>``, but ``logging`` also fronts a large family
# of NON-destination sub-commands (``logging buffered``, ``logging trap``,
# ``logging level``, ``logging format`` …).  Harvest the FIRST IP-literal token
# on any ``logging`` line and validate it with :mod:`ipaddress` — a numeric
# sub-command argument is never a valid IPv4/IPv6 literal, so the guard rejects
# the noise structurally (mirrors cisco_iosxe_cli ``_SYSLOG_LINE_RE``).
_SYSLOG_LINE_RE = re.compile(r"^[^\S\n]*logging[^\S\n]+(\S.*)$", re.IGNORECASE | re.MULTILINE)


def _first_address(words: str) -> str:
    """The first word of *words* that is an IP address, or ``""``: the
    syslog server of a ``logging`` line (:data:`_SYSLOG_LINE_RE`)."""
    for token in words.split():
        try:
            ipaddress.ip_address(token)
        except ValueError:
            continue
        return token
    return ""


def _syslog_server_of(line: str) -> str:
    """The syslog server of a ``logging`` *line*, or ``""`` where the
    line names none (``logging buffered 10000``, ``logging host
    <a host name>``), which nothing reads."""
    m = _SYSLOG_LINE_RE.match(line)
    return _first_address(m.group(1)) if m else ""


_IP_ROUTE_RE = re.compile(
    # ``ip route 0.0.0.0/0 10.0.0.1`` or ``ip route 10.0.0.0/8 Null0``,
    # plus the per-VRF form ``ip route vrf MGMT 0.0.0.0/0 192.168.2.1``.
    # The optional ``vrf <name>`` infix (group 1) lands on
    # ``CanonicalStaticRoute.vrf`` and round-trips through render
    # (mirrors the cisco_iosxe_cli graduation, PR #24).
    # Next-hop group 4 is an IP literal (gateway) OR an egress interface.  The
    # two-token ``ip route <prefix> <iface> <gateway>`` form adds an optional
    # dotted-quad gateway (group 5) after the interface; without it EOS's
    # ``ip route <agg> Null0 10.1.1.1`` lost the gateway (its leading octet was
    # mis-harvested as the admin distance — HEAD-review L1-1).  A trailing
    # integer (group 6) is the administrative distance (1-255) → ``metric``.
    # The ``(?=[^\S\n]|$)`` boundary stops the distance group from biting a partial
    # digit run off a following token; every optional group keeps the plain
    # ``ip route <prefix> <next-hop>`` form byte-identical.
    # ``egress-vrf <name>`` after the destination (group 4) names the VRF
    # the next hop is in; the next hop then shifts to group 5.
    r"^ip route[^\S\n]+(?:vrf[^\S\n]+(\S+)[^\S\n]+)?(\d+\.\d+\.\d+\.\d+)/(\d+)[^\S\n]+"
    r"(?:egress-vrf[ \t]+(\S+)[ \t]+)?(\S+)"
    r"(?:[^\S\n]+(\d+\.\d+\.\d+\.\d+))?(?:[^\S\n]+(\d+))?(?=[^\S\n]|$)",
    re.MULTILINE,
)
_IPV6_ROUTE_RE = re.compile(
    # ``ipv6 route 2001:db8::/48 2001:db8::1`` — v6 uses the ``ipv6 route``
    # keyword with the prefix form (does not overlap ``^ip route``).
    # The optional ``vrf <name>`` infix mirrors the v4 form above.  Group 4 is
    # the optional two-token gateway (``ipv6 route <prefix> <iface> <v6-gw>``);
    # it must contain a colon so a bare admin-distance integer (group 5) is not
    # mistaken for a gateway.  ``(?=[^\S\n]|$)`` boundary as in the v4 form.
    # ``egress-vrf <name>`` as in the v4 form (group 3).
    r"^ipv6 route[^\S\n]+(?:vrf[^\S\n]+(\S+)[^\S\n]+)?([0-9A-Fa-f:]+/\d+)[^\S\n]+"
    r"(?:egress-vrf[ \t]+(\S+)[ \t]+)?(\S+)"
    r"(?:[^\S\n]+([0-9A-Fa-f]*:[0-9A-Fa-f:]*))?(?:[^\S\n]+(\d+))?(?=[^\S\n]|$)",
    re.MULTILINE,
)
_SNMP_COMMUNITY_RE = re.compile(
    # ``snmp-server community <name> [view <v>] [ro | rw] [ipv6 <acl>]
    # [<acl>]``: the string and the rest of its line.
    r"^snmp-server community[^\S\n]+(\S+)([^\n]*)",
    re.MULTILINE | re.IGNORECASE,
)
#: The words of a community line that say its access and nothing else;
#: read-only where neither is given (Arista, ``snmp-server community``).
_COMMUNITY_RO = frozenset({"ro"})
_COMMUNITY_RW = frozenset({"rw"})
_SNMP_LOCATION_RE = re.compile(
    r"^snmp-server location[^\S\n]+(.+)$",
    re.MULTILINE,
)
_SNMP_CONTACT_RE = re.compile(
    r"^snmp-server contact[^\S\n]+(.+)$",
    re.MULTILINE,
)
# A host the tree's trap hosts hold: one sent v1 or v2c notifications,
# with a community, or SNMPv3 ones as the user its line names where
# the community goes (`... version 3 {noauth|auth|priv} <user>`).  A
# `version 3` line that states no level and user is not read: read as
# a v2c host, as it once was, it was sent the tree's first community.
# It is a row (`host_line_trap_host`, `_snmp_host_of`).  So is a
# line that names a VRF other than `default` (`vrf <name>`) or a
# UDP port other than 162 (`udp-port <n>`): the tree holds neither,
# and such a host was written in the target's global table to port
# 162, where its traps reach nothing.
_SNMP_HOST_RE = re.compile(
    r"^snmp-server host[^\S\n]+(\d+\.\d+\.\d+\.\d+)(?![\d.])"
    r"([^\n]*)",
    re.MULTILINE,
)


def _snmp_host_of(line: str) -> CanonicalSNMPTrapHost | None:
    """The trap host an ``snmp-server host`` *line* states, or ``None``
    where it is not read (:func:`host_line_trap_host`): a ``version 3``
    line that names no level and user, and a line that names another
    VRF or UDP port, is a row."""
    m = _SNMP_HOST_RE.match(line)
    return host_line_trap_host(
        m.group(1), m.group(2), default_vrf=_DEFAULT_VRF,
    ) if m else None


# SNMPv3 user on Arista EOS.  Canonical grammar accepts both native
# EOS forms and Cisco-ish pasted forms:
#
#   snmp-server user <name> <group> v3 [auth {md5|sha|...} <pass>]
#                                     [priv {des|aes|aes128|aes192|
#                                     aes256} [keybits?] <pass>]
#
# EOS natively uses ``aes`` (AES-128 default) / ``aes192`` /
# ``aes256`` as single tokens but tolerates the Cisco-style
# ``aes 128`` two-token form on ingest.  The keybits group is
# optional to match both.
#
# ``localized <engineID>`` is the optional ENGINE clause, which sits BETWEEN
# ``v3`` and the auth clause per the EOS command reference:
#     snmp-server user user_name group_name [AGENT] VERSION [ENGINE][SECURITY]
#     ENGINE   = localized <engineID>
#     SECURITY = auth <meth> <pass> [priv <meth> <pass>]
# It says the key that follows is already localised against THAT engine ID.
# This regex had no place for it and ended ``\s*$``, so such a line matched
# NOTHING and the whole user disappeared -- a silent loss, not the documented
# "parse-and-ignore".  ⚠️ Grammar taken from the vendor command reference; the
# EOS manual shows no running-config example of the clause, and no committed
# fixture carries one.
_SNMP_V3_USER_RE = re.compile(
    r"^snmp-server[^\S\n]+user[^\S\n]+(\S+)[^\S\n]+(\S+)[^\S\n]+v3"
    r"(?:[^\S\n]+localized[^\S\n]+(\S+))?"
    r"(?:[^\S\n]+auth[^\S\n]+(md5|sha|sha224|sha256|sha384|sha512)[^\S\n]+(\S+))?"
    r"(?:[^\S\n]+priv[^\S\n]+(des|3des|aes|aes128|aes192|aes256)"
    r"(?:[^\S\n]+(128|192|256))?[^\S\n]+(\S+))?"
    r"[^\S\n]*$",
    re.IGNORECASE | re.MULTILINE,
)

#: Username grammar (EOS flavour).  Three observed forms:
#:   username admin privilege 15 role network-admin nopassword
#:   username X privilege 15 secret sha512 $6$...
#:   username X secret 5 $1$...
#: ``role`` and ``secret``/``nopassword`` are optional; ``privilege``
#: defaults to 1 when absent.
#:
#: The line is the account's only where these are ALL it says (the
#: pattern ends at the end of the line).  EOS prints a user's SSH key
#: on a ``username`` line of its own -- ``username <name> ssh-key
#: <key>``, ``sshkey`` before EOS 4.20.10 (the version test of the
#: arista.eos collection's ``eos_user`` module) -- and a pattern that
#: stopped after its optional groups took such a line for a second
#: account with no password: a second record of the main line's
#: name, or a record of a user with no line of its own.  The tree holds no
#: key, so the line is read by nothing and is a ``username`` row
#: (:func:`_rows_for_what_no_reader_takes`), as on NX-OS and OS10.
#:
#: All intra-line whitespace matchers use ``[^\S\n]`` (any whitespace
#: except newline) rather than ``\s``.  Critical: the plain ``\s``
#: form bleeds across line boundaries on multi-user blocks — a
#: trailing optional group would consume ``\nusername`` from the next
#: line, making that line's entry disappear from finditer.
_WS = r"[^\S\n]"
_USERNAME_RE = re.compile(
    rf"^username{_WS}+(?P<name>\S+)"
    rf"(?:{_WS}+privilege{_WS}+(?P<priv>\d+))?"
    rf"(?:{_WS}+role{_WS}+(?P<role>\S+))?"
    rf"(?:{_WS}+(?P<pwmode>nopassword|secret{_WS}+\S+{_WS}+\S+))?"
    rf"{_WS}*$",
    re.MULTILINE,
)

#: ``aaa authorization commands all default local``: the switch asks,
#: for each command, whether the role of the account allows it.  The
#: methods are group 1.
_COMMANDS_AUTHORIZED_RE = re.compile(
    r"^aaa[^\S\n]+authorization[^\S\n]+commands[^\S\n]+\S+[^\S\n]+\S+[^\S\n]+(\S.*)$",
    re.MULTILINE,
)
#: ``aaa authorization policy local default-role <name>``: the role of
#: an account that states none.  Without the line it is
#: ``network-operator`` (Arista, "User Security":
#: https://www.arista.com/en/um-eos/eos-user-security).
_DEFAULT_ROLE_RE = re.compile(
    r"^aaa[^\S\n]+authorization[^\S\n]+policy[^\S\n]+local[^\S\n]+default-role[^\S\n]+(\S+)",
    re.MULTILINE,
)
_DEFAULT_ROLE = "network-operator"


def _role_of_an_account_with_none(raw: str) -> str:
    """The role a local account that names none is in: ``""`` where the
    switch does not ask a role (no ``aaa authorization commands ...
    local`` line), so that the privilege level says what the account may
    do; otherwise the default role.

    ``privilege 15`` with no role is an administrator on the first
    switch, and on the second an account that may only look.
    """
    asked = any(
        "local" in m.group(1).split()
        for m in ticked(_COMMANDS_AUTHORIZED_RE.finditer(raw))
    )
    if not asked:
        return ""
    stated = [m.group(1) for m in ticked(_DEFAULT_ROLE_RE.finditer(raw))]
    return stated[-1] if stated else _DEFAULT_ROLE


# RADIUS server line (legacy Cisco-derived one-liner that EOS preserved).
# Form: ``radius-server host <ip> [auth-port N] [acct-port N] [key SECRET]``
# Token order is fixed (host first) but the optional clauses may appear in
# any order on the wire.  Match host + remainder, then post-extract.
# NOTE the ``[^\S\n]`` (whitespace-except-newline) matchers, NOT ``\s``.
# A bare ``radius-server host <ip>`` line (no trailing clauses — exactly
# what render emits for a key-less server) followed by another
# ``radius-server host ...`` line would, with a plain ``\s*`` before the
# ``(.*)`` tail, let the ``\s*`` consume the newline and the ``(.*)``
# bleed into the NEXT line — swallowing entries + cross-attributing keys
# on a render->re-parse round-trip (same line-bleed hazard the username
# regex documents above).  ``[^\S\n]*`` keeps the match on one line.
_RADIUS_SERVER_RE = re.compile(
    r"^radius-server[^\S\n]+host[^\S\n]+(\d+\.\d+\.\d+\.\d+)[^\S\n]*(.*)$",
    re.MULTILINE,
)
_RADIUS_AUTH_PORT_RE = re.compile(r"\bauth-port\s+(\d+)")
_RADIUS_ACCT_PORT_RE = re.compile(r"\bacct-port\s+(\d+)")
# Key payload: ``key [<type>] <secret>``, the secret a bare token or a
# quoted string.  EOS prints ``key 7 <blob>``; 0, or no type, is the
# secret as typed, and any other type a form only EOS reads, carried
# behind EOS_ENVELOPE (see _radius_key).  Until 2026-10 this read
# ``key 7 <blob>`` as the secret ``7``.
_RADIUS_KEY_RE = re.compile(
    r'(?<![\w-])key\s+(?:(\d+[a-z]?)\s+)?(?:"([^"]*)"|(\S+))'
)


def _radius_key(key_type: str, key_val: str) -> str:
    """The canonical value of ``key [<type>] <secret>``.

    Type 0, or none, is the secret as typed.  Any other type -- EOS
    prints ``key 7`` -- is carried behind :data:`EOS_ENVELOPE` with its
    type, so that no other platform takes it for the secret and an EOS
    output writes it back as it was.  Whether EOS's type 7 is Cisco's
    is not established, so an IOS-XE ``key 7`` is not written here
    either.
    """
    if not key_val:
        return ""
    if not key_type or key_type == "0":
        return key_val
    return f"{EOS_ENVELOPE}{key_type} {key_val}"

# Top-level VRF declaration.  Modern EOS (4.23+) uses ``vrf instance <name>``;
# older EOS (<=4.22) uses ``vrf definition <name>`` for the identical stanza.
# Accept both so a legacy config's VRFs aren't silently dropped from
# routing_instances.  RD + RTs are populated later from the router-bgp pass.
_VRF_INSTANCE_RE = re.compile(
    r"^vrf[^\S\n]+(?:instance|definition)[^\S\n]+(\S+)[^\S\n]*$", re.MULTILINE
)
# (#21) Indented body lines inside a ``vrf instance|definition`` stanza.
# Pre-4.23 EOS (the ``vrf definition`` dialect) carries rd / description /
# route-target IOS-style in the stanza body; the header-only harvest dropped
# them.  ``route-target`` accepts the optional EOS ``evpn`` keyword.
_VRF_RD_RE = re.compile(r"^\s+rd\s+(\S+)\s*$")
# Capture is anchored ``\S.*`` (value starts non-space, run to EOL) rather than
# a lazy ``(.+?)\s*$``: the lazy quantifier competing with the trailing ``\s*``
# over the same whitespace is a polynomial-ReDoS — a ``description a<many
# spaces>!`` line backtracks O(n^2) (CodeQL py/polynomial-redos).  ``\s+`` and
# ``\S`` are disjoint classes so there is exactly one split; the ``.strip()``
# on the captured group still trims any trailing whitespace ``.*`` absorbed.
_VRF_DESC_RE = re.compile(r"^\s+description\s+(\S.*)$")
#: ``vrrp <gid> session description <text>`` (operator-supplied), and
#: ``vrrp <gid> description <text>``, the older form.  Module-level so the
#: ReDoS-hardening guard can pin it; ``(\S.*)`` not ``(.+?)\s*$`` for the same
#: reason as ``_VRF_DESC_RE`` above (the consumer ``.strip()``s the capture).
_VRRP_DESCRIPTION_RE = re.compile(
    r"^vrrp\s+(\d+)\s+(?:session\s+)?description\s+(\S.*)$"
)
_VRF_RT_RE = re.compile(
    r"^\s+route-target\s+(import|export|both)\s+(?:evpn\s+)?(\S+)\s*$"
)
#: An interface header: one word, or a type and its number written
#: apart (``interface Ethernet 1``), which EOS takes and prints together.
#: A header that names no ONE interface is taken out before any reader
#: sees it (``without_stanzas_of_no_one_interface``).
_INTERFACE_HEADER_RE = re.compile(r"^interface\s+(\S+)(?:\s+(\S+))?\s*$")


def _interface_named(line: str) -> str | None:
    """The interface a header *line* names, or ``None`` where the
    line is no interface header: one word, or a type and its number
    written apart, joined (``Ethernet 1`` -> ``Ethernet1``).  Matched
    as one word, a header of two opened no stanza, and its interface
    was in no record and no row."""
    m = _INTERFACE_HEADER_RE.match(line)
    return spaced_port_name(m.group(1), m.group(2)) if m else None


def _parse_vrf_stanzas(raw: str) -> list[CanonicalRoutingInstance]:
    """Harvest ``vrf instance|definition <name>`` stanzas INCLUDING the body
    (rd / description / route-target), mirroring cisco_iosxe_cli's
    ``_parse_routing_instances``.  The header-only predecessor created the
    instance with an empty RD/description, so a legacy ``vrf definition`` RD
    was silently lost (2026-07-06 review MEDIUM #21).  The ``_parse_router_bgp``
    pass merges by name on top and its RD wins where present (EOS precedence).
    """
    once = Uniques()

    def _on_line(line: str, current: CanonicalRoutingInstance) -> None:
        dm = _VRF_DESC_RE.match(line)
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
                once.add(current.rt_imports, rt)
            if direction in ("export", "both"):
                once.add(current.rt_exports, rt)

    return scan_stanzas(
        raw.splitlines(),
        is_header=_VRF_INSTANCE_RE.match,
        open_scratch=lambda m: CanonicalRoutingInstance(name=m.group(1)),
        on_line=_on_line,
        build=lambda ri: ri,
        is_terminator=lambda line: (
            line.startswith("!") or (line and not line[0].isspace())
        ),
    )

# VARP system-wide MAC (Wave C anycast-gateway wire-up).  Form:
# ``ip virtual-router mac-address 00:1c:73:00:dc:01``.  Top-level
# (non-indented) line; one per chassis.  EOS only supports a
# system-wide MAC for VARP — per-IP overrides are NOT a thing on
# Arista, hence the ``virtual_gateway_mac`` per-address field is
# declared lossy in the codec's capability matrix.  See
# ``docs/v0.2.0-planning/02-anycast-gateway/02-per-vendor-grammar.md``
# § "Arista EOS (VARP)" — edge case 3 documents the top-level
# placement.
_GLOBAL_VARP_MAC_RE = re.compile(
    r"^ip[^\S\n]+virtual-router[^\S\n]+mac-address[^\S\n]+(\S+)[^\S\n]*$",
    re.IGNORECASE | re.MULTILINE,
)

#: EOS release from the ``! device:`` banner, e.g.
#: ``! device: sw1 (DCS-7280SR, EOS-4.27.0F)`` → ``4.27.0F``.  The banner
#: is the only place EOS emits its release string; the ``.swi`` boot line
#: carries an image *filename* (``vEOS-lab.swi``), not a version, so we
#: anchor on the parenthesised ``EOS-<ver>)`` form to avoid matching it.
#: Captures the full token (4-segment ``4.21.1.1F`` and ``4.22.4M-2GB``).
_VERSION_RE = re.compile(r"EOS-([\w.\-]+)\)")


def _extract_version(raw: str) -> str:
    """Return the EOS release string from the ``! device:`` banner.

    Stored as :attr:`CanonicalIntent.source_version` (metadata only); the
    render path synthesises a fresh banner rather than echoing this, so it
    is informational.  Returns ``""`` when no banner is present.
    """
    m = _VERSION_RE.search(raw)
    return m.group(1) if m else ""


def _vrrp_group_for(
    iface: CanonicalInterface, gid: int, mode: str = "vrrp",
) -> CanonicalVRRPGroup:
    """Find-or-create a :class:`CanonicalVRRPGroup` on *iface*.

    Multiple ``vrrp <gid> <subcommand>`` lines on the same interface
    converge onto the same group record by ``group_id``.  The first
    line seen wins on ``mode`` (caller may pass a non-default mode
    once and subsequent calls inherit it).
    """
    for g in iface.vrrp_groups:
        if g.group_id == gid:
            return g
    g = CanonicalVRRPGroup(group_id=gid, mode=mode)
    iface.vrrp_groups.append(g)
    return g


def _vrrp_versions_settled(interfaces: list[CanonicalInterface]) -> None:
    """Give each VRRP group the version EOS runs it in, once the whole
    config is read.

    EOS runs a group's IPv4 addresses in version 2 unless ``vrrp <id>
    ipv4 version 3`` says otherwise, and its IPv6 addresses in version 3
    alone (EOS User Manual 4.37.1F, "VRRP and VARP": the IPv6 version
    "is not configurable").  So a group whose lines state no version
    holds the row of ``VRRP_VERSION_NOT_STATED``, and a group of IPv6
    addresses alone holds 3, whatever its IPv4 version line says: that
    line has no address there to act on.  The tree holds one version for
    a group, so a group of both families holds its IPv4 addresses'
    version, and its IPv6 addresses run 3 on the switch all the same (a
    known limitation).
    """
    for iface in interfaces:
        for group in iface.vrrp_groups:
            if group.virtual_ipv6s and not group.virtual_ips:
                group.vrrp_version = 3
            elif group.vrrp_version is None:
                group.vrrp_version = VRRP_VERSION_NOT_STATED["arista_eos"]


# VLAN stanza: ``vlan <id>`` optionally followed by ``   name <name>``.
_VLAN_HEADER_RE = re.compile(r"^vlan\s+(\d+)\s*$")


# ---------------------------------------------------------------------------
# DHCP server: :mod:`.dhcp_pools` reads ``dhcp server [vrf <name>]`` and its
# subnets, as Arista documents them, and each interface's ``dhcp server
# ipv4``.  ``ip dhcp pool`` is no form of EOS's server; its stanzas are
# named in a row, and their header is one this parser reads by its
# indentation (the check for a text with none asks after it).
_DHCP_POOL_HEADER_RE = IP_DHCP_POOL_RE
_DHCP_SERVER_HEADER_RE = SERVER_HEADER_RE


# ---------------------------------------------------------------------------
# Text that is no line of the config, and a text with no indentation
# ---------------------------------------------------------------------------

#: ``router bgp <asn>`` in column 0 opens the BGP section
#: (:func:`_parse_router_bgp`).
_ROUTER_BGP_RE = re.compile(r"router bgp ")

#: A route target of a ``router bgp`` block.  In a VRF's block the
#: address family stands before the value (``route-target import evpn
#: 65000:1``).  A statement that holds more than a value (``evpn
#: route-map <name>``, ``evpn range ...``) is no route target.
_ROUTE_TARGET_RE = re.compile(
    r"route-target (import|export|both) (?:(?:evpn|vpn-ipv4|vpn-ipv6) )?(\S+)"
)

#: The headers of the stanzas this parser reads by their indentation.
#: In a text with no indentation, one of them followed by a line that
#: is none of them, no ``!``, no comment, no ``exit`` and no ``end`` has
#: its body at the left margin (:func:`.._scanner.first_flat_stanza`).
_STANZA_HEADERS = (
    _INTERFACE_HEADER_RE, _VLAN_HEADER_RE, _VRF_INSTANCE_RE,
    _DHCP_POOL_HEADER_RE, _DHCP_SERVER_HEADER_RE, _ROUTER_BGP_RE,
)

#: A line that opens a body of text that runs to a line that is ``EOF``
#: and nothing else.  ``banner login`` / ``banner motd`` (group
#: ``banner``) is in column 0, its body as it was typed, and the body
#: ends at a line ``EOF`` in column 0: so Arista's pyeapi reads a
#: printed banner, and a line `` EOF`` with white space in front of it
#: is the banner's text.  A banner line may begin with ``!``.
#: ``comment`` is typed in a mode and ended by ``EOF`` ("case
#: sensitive", Arista's manual).  An RCF ``code unit <name>`` body keeps
#: the white space it was typed with, and its ``EOF`` is indented (at a
#: depth Arista's own tools do not agree on).  A multi-line ``action
#: bash`` is a body as Arista's config generator prints it.  The
#: indented openers' ``EOF`` may be indented.  One pattern, not five: it
#: is asked of every line of a config.
_OPENS_A_BODY_RE = re.compile(
    r"^(?:(?P<banner>banner[ \t]+(?:login|motd))"
    r"|[ \t]*(?:comment|code[ \t]+unit[ \t]+\S+|action[ \t]+bash"
    r"|protocol[ \t]+https[ \t]+(?P<certificate>certificate)))[ \t]*$",
    re.IGNORECASE,
)
#: ``protocol https certificate`` (group ``certificate``) is followed,
#: as Arista's config generator prints it, by a certificate and then its
#: key, each a body ended by ``EOF``.  No switch printout of it is to
#: hand, so each body opens only where the next line that is not empty
#: begins as PEM text does: a printout with one body, or none, is read
#: as it was before any body was known.
_PEM_BEGINS = "-----BEGIN"

#: Said of a body that no ``EOF`` line ends.  It quotes nothing of the
#: text: a parse failure is logged, and what a message quotes from a
#: config never goes to a log.
UNENDED_BODY_MESSAGE = (
    "arista_eos: line {line} opens a block of text -- a banner, a "
    "comment, a certificate and its key, or a script -- that runs to "
    "the end of this text: a line that is `EOF` ends each such block, "
    "and the last one opened has none.  Read as it stands, every line "
    "after line {line} is text, and no line of it is configuration.  "
    "Paste the output of `show running-config` whole, with each "
    "block's `EOF` line."
)

#: Said of a text with no indentation.  It quotes nothing of the text
#: either.  It gives this parser's reason, not the switch's: what EOS
#: itself makes of such a text is not stated by Arista (the vendor page
#: says what it is inferred to do).
FLAT_TEXT_MESSAGE = (
    "arista_eos: this text has no indentation.  No line but a comment "
    "begins with a space or a tab.  `show running-config` "
    "prints the lines of a stanza indented under it, and this parser "
    "tells which lines belong to a stanza by their indentation, so it "
    "cannot tell where a stanza of this text ends: line {line} opens "
    "one, and the line after it is at the left margin.  "
    "Paste the output of `show running-config` as the switch prints "
    "it, with its indentation."
)


def _line_end(line: str) -> str:
    """What ends *line*, one of ``str.splitlines(keepends=True)``'s."""
    kept = line.splitlines()
    return line[len(kept[0]):] if kept else line


#: What a line of a body may end with (:data:`.._scanner.LINE_END_MESSAGE`):
#: a line feed, printed ``\r\n`` too, or nothing at the end of the text.
_DEVICE_LINE_ENDS = ("\n", "\r\n", "")


def _ends_as_the_switch_ends(line: str, number: int) -> None:
    """Refuse *line*, numbered *number*, of a body or that opens one,
    when it ends in another of the characters ``str.splitlines`` ends a
    line at (a form feed, a vertical tab, a carriage return alone ...):
    the switch ends a line at a line feed, so its ``EOF`` line, and so
    where the configuration goes on, is not where these lines say."""
    if _line_end(line) not in _DEVICE_LINE_ENDS:
        raise ParseError(
            LINE_END_MESSAGE.format(codec="arista_eos", line=number, command="show running-config"),
            path=f"line {number}", snippet="",
        )


def _eof_stripped(line: str) -> bool:
    """Whether *line* is ``EOF``, white space around it allowed."""
    return line.strip() == "EOF"


def _eof_in_column_0(line: str) -> bool:
    """Whether *line* is ``EOF`` in column 0, white space after it
    allowed: the end of a banner."""
    return line.rstrip() == "EOF"


def without_bodies(raw: str) -> str:
    """*raw* with every line of each body that runs to ``EOF`` made empty.

    A body is the lines after a line that opens one
    (:data:`_OPENS_A_BODY_RE`), up to and including the first line that is
    ``EOF`` (case-sensitive): for a banner, ``EOF`` in column 0, white
    space after it allowed; for the other openers, ``EOF`` once its white
    space is stripped.  After ``protocol https certificate`` a body opens
    only at a line that begins as PEM text does (:data:`_PEM_BEGINS`), the
    first line after it that is not empty, and then once more for the
    key after the certificate's ``EOF``.  A banner is text the switch
    shows, not configuration: read as lines of the config, a banner's
    words were accounts, VLANs, routes and interfaces.  The line that
    opens a body stays (no reader takes it); each line of the body is
    left as its line end only, so every line keeps its number.  A text
    with no body is returned as it is.  A line that opens a body, or is
    in one, and ends in another character than a line feed is refused
    (:func:`_ends_as_the_switch_ends`).

    Raises:
        ParseError: A body has no ``EOF`` line before the end of the
            text, or a line that opens one or is in one ends in another
            character than a line feed.  The message names the line and
            quotes nothing of the text.
    """
    lines = raw.splitlines(keepends=True)
    # Inside a body: how its ``EOF`` line is told (None: in no body).
    ends: Callable[[str], bool] | None = None
    # After ``protocol https certificate``: how many PEM bodies may
    # still open (the certificate, then its key).
    pem_owed = 0
    opened_at = 0
    blanked = False
    for index, line in enumerate(ticked(lines)):
        if ends is None and pem_owed:
            if not line.strip():
                continue
            if line.strip().startswith(_PEM_BEGINS):
                pem_owed -= 1
                ends = _eof_stripped
            else:
                # No body, or no more of them: the line is the config's.
                pem_owed = 0
        if ends is not None:
            _ends_as_the_switch_ends(line, index + 1)
            if ends(line):
                ends = None
            # The line being walked, never one ahead of it.
            lines[index] = _line_end(line)
            blanked = True
            continue
        opener = _OPENS_A_BODY_RE.match(line.rstrip())
        if opener:
            opened_at = index + 1
            _ends_as_the_switch_ends(line, opened_at)
            if opener.group("certificate"):
                pem_owed = 2
            elif opener.group("banner"):
                ends = _eof_in_column_0
            else:
                ends = _eof_stripped
    if ends is not None:
        raise ParseError(
            UNENDED_BODY_MESSAGE.format(line=opened_at),
            path=f"line {opened_at}", snippet="",
        )
    return "".join(lines) if blanked else raw


def _refuse_a_flat_text(raw: str) -> None:
    """Raise :class:`ParseError` for a text with no indentation whose
    stanzas have their bodies at the left margin.

    This parser reads a stanza's lines by their indentation.  Without
    it, it read a dedented line as a line of the top level: a nested
    ``vlan <id>`` under ``router bgp`` became a second VLAN, and every
    address, description, membership, LAG, VNI and route target was
    lost, in jobs that said ``completed`` or were ``partial`` for
    another reason, none saying a line was not read.  Reading such a
    text as the switch is inferred to (by the mode each command leaves
    open; Arista does not say) would need every mode's words, which no
    Arista page lists.  So it is refused, in this parser's words.  The
    shape is :func:`.._scanner.first_flat_stanza`'s, with this parser's
    headers (:data:`_STANZA_HEADERS`): a text with SOME lines dedented
    is read by its indentation.  White space in front of a line that is
    no space or tab (a no-break space) is no indentation: the interface,
    VLAN and ``router bgp`` readers take such a line for one at the
    margin.

    Raises:
        ParseError: For a text of that shape.  The message gives the
            number of the line that opens the first such stanza and
            quotes nothing of the text.
    """
    # The module's tuple, read at the call: a test that changes it
    # changes what is asked.
    flat_at = first_flat_stanza(raw, _STANZA_HEADERS)
    if flat_at is not None:
        raise ParseError(
            FLAT_TEXT_MESSAGE.format(line=flat_at),
            path=f"line {flat_at}", snippet="",
        )


def _indent(line: str) -> int:
    """The width of *line*'s indentation, a tab counted as one."""
    return len(line) - len(line.lstrip())


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


#: The lines in column 0 a reader of this module takes, by what each
#: reader asks of a line: a pattern's ``match``, or a function that
#: gives what the line holds and nothing where it is not read.  A line
#: none of them takes is translated by nothing
#: (:func:`_rows_for_what_no_reader_takes`).  A reader that is added to
#: the parse is added here, and the other way round.  An ``interface``
#: header is not here: it is a record or a row of its own
#: (:func:`_an_interface_header_is_said`).  Nor is ``router bgp``, read
#: only for what it says of a VRF and of an EVPN VLAN: its sessions are
#: not translated, and its header is a row.  An ``snmp-server
#: community`` line is a community, or counted in the row of
#: communities a view or an ACL restricts (:func:`_parse_snmp_communities`).
_TOP_LEVEL_READERS: tuple[Callable[[str], object], ...] = (
    _HOSTNAME_RE.match,
    _CLOCK_TIMEZONE_RE.match,
    _DNS_SERVER_RE.match,
    _DNS_DOMAIN_RE.match,
    _NTP_SERVER_RE.match,
    _syslog_server_of,
    _IP_ROUTE_RE.match,
    _IPV6_ROUTE_RE.match,
    _GLOBAL_VARP_MAC_RE.match,
    _SNMP_COMMUNITY_RE.match,
    _SNMP_LOCATION_RE.match,
    _SNMP_CONTACT_RE.match,
    _snmp_host_of,
    _SNMP_V3_USER_RE.match,
    _USERNAME_RE.match,
    _RADIUS_SERVER_RE.match,
    _VRF_INSTANCE_RE.match,
    _VLAN_HEADER_RE.match,
    _DHCP_SERVER_HEADER_RE.match,
    _DHCP_POOL_HEADER_RE.match,
)

#: Words of a session, not of the configuration: a pasted ``configure
#: terminal``, ``end`` or ``write memory`` holds nothing to translate.
_SESSION_WORDS = frozenset({"configure", "end", "exit", "write"})

#: The words EOS configurations begin a line in column 0 with, which a
#: row may show: from Arista's global configuration commands and the
#: committed EOS inputs.  A line that begins with another word is said
#: all the same, in a row that counts such lines and shows none of
#: their text (:func:`_rows_for_what_no_reader_takes`).  A word missing
#: here costs a row its name, never the row.
_COMMAND_WORDS = frozenset({
    "aaa", "alias", "arp", "banner", "bfd", "boot", "class-map", "clock",
    "cvx", "daemon", "dhcp", "dns", "dot1x", "email", "enable",
    "errdisable", "event-handler", "event-monitor", "hardware",
    "hostname", "interface", "ip", "ipv6", "lacp", "link", "lldp",
    "load-interval", "logging", "mac", "management", "mlag", "monitor",
    "mpls", "ntp", "peer-filter", "platform", "policy-map", "poe",
    "port-channel", "prompt", "ptp", "qos", "queue-monitor",
    "radius-server", "role", "route-map", "router", "schedule",
    "service", "sflow", "snmp-server", "spanning-tree", "switchport",
    "system", "tacacs-server", "tap", "track", "traffic-policies",
    "transceiver", "username", "vlan", "vmtracer", "vrf", "vxlan",
})

#: The words of :data:`_COMMAND_WORDS` whose second word says which of
#: their commands a line is (``ntp server``, ``logging buffered``,
#: ``management api``, ``router bgp``).  After any other the second word
#: is often a name the operator chose (``daemon``, ``route-map``,
#: ``username``), which a row does not show
#: (``_tier3_detection.command_label``).
_FAMILIES = frozenset({
    "aaa", "arp", "banner", "bfd", "boot", "clock", "dhcp", "dns",
    "dot1x", "enable", "errdisable", "event-monitor", "hardware",
    "interface", "ip", "ipv6", "lacp", "link", "lldp", "load-interval",
    "logging", "mac", "management", "mlag", "monitor", "mpls", "ntp",
    "platform", "poe", "port-channel", "ptp", "qos", "queue-monitor",
    "radius-server", "router", "service", "sflow", "snmp-server",
    "spanning-tree", "switchport", "system", "tacacs-server", "tap",
    "transceiver", "vlan", "vmtracer", "vrf", "vxlan",
})


def _an_interface_header_is_said(line: str) -> bool:
    """Whether the ``interface`` header *line* is a record or a VXLAN
    container (:func:`_interface_named`) or the header of a stanza that
    is taken out and has a row of its own (``_helpers.
    without_stanzas_of_no_one_interface``: one that names no one
    interface)."""
    return _interface_named(line) is not None or (
        len(line.split(None, 2)) > 1 and not one_interface_named(line)
    )


def _taken(line: str) -> bool:
    """Whether a reader of this module takes the line in column 0
    *line* (:data:`_TOP_LEVEL_READERS`, an ``interface`` header that
    :func:`_an_interface_header_is_said`), or a Tier-3 pattern gives it
    a row of its own (``_tier3_detection.is_an_iosxe_cli_section_line``,
    the patterns the codec's ``parse()`` gives the text)."""
    if line.split(None, 1)[0].lower() == "interface" and _an_interface_header_is_said(line):
        return True
    if any(reader(line) for reader in _TOP_LEVEL_READERS):
        return True
    return is_an_iosxe_cli_section_line(line)


def _object_lines_a_group_tracks(raw: str) -> frozenset[str]:
    """The ``track`` lines in column 0 that are translated whole: each
    defines an object by an interface's line protocol
    (:data:`_TRACK_LINE_PROTOCOL_RE`), a VRRP group names the object in
    a ``tracked-object`` line whose tracking the tree holds
    (:data:`_TRACKED_OBJECT_LINE_RE`), and no line stands under it (a
    delay, which no reader takes).

    The tree holds the interface in the group that tracks it, so such
    a line is no statement left out; any other ``track`` line is.
    """
    used = {m.group("object") for m in ticked(_TRACKED_OBJECT_LINE_RE.finditer(raw))}
    if not used:
        return frozenset()
    return frozenset(
        m.group(0).rstrip()
        for m in ticked(_TRACK_LINE_PROTOCOL_RE.finditer(raw))
        if m.group("object") in used and not _INDENTED_LINE_RE.match(raw, m.end())
    )


def _rows_for_what_no_reader_takes(raw: str) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for the lines in column
    0 that nothing translates.

    A line in column 0 is a statement of the top level, or the header
    of a stanza whose lines are under it.  One that no reader takes
    (:func:`_taken`) and that is not a word of a session
    (:data:`_SESSION_WORDS`) is in no output, and a row says so
    (``_tier3_detection.unread_top_level_rows``): a row of its command
    word (:data:`_COMMAND_WORDS`, :data:`_FAMILIES`), one for each kind
    of line, past ``_tier3_detection.LEFT_OUT_ROWS_SHOWN`` of them one
    that counts the rest; a line that begins with a word EOS
    configurations are not seen to begin with is counted in one row,
    with the number of the first such line and nothing of its text
    (``_tier3_detection.no_command_row``), which is no sign that the
    text was a config.  A line that does not begin with a letter is no
    command, and is not counted.

    Up to 0.7.7 only the kinds a Tier-3 pattern named had a row, and an
    EOS config's BGP and OSPF, its access and prefix lists, its spanning
    tree, its AAA, its eAPI and its logging settings were in no output
    and no row, in jobs that said ``completed`` -- while the codec's own
    docstring said they were routed to the banner.  So every line is
    asked, not a list of kinds, as the OS10 parser asks them.  Not
    reached: a line of a stanza (indented) that the stanza's reader
    does not take.

    A ``track`` line whose object a VRRP group tracks is taken
    (:func:`_object_lines_a_group_tracks`); up to 0.8.2 it had a row
    in every case.

    Args:
        raw: The text the readers are given, its bodies emptied
            (:func:`without_bodies`) and before any stanza is taken out
            of it, so that a line has the number it has in the text
            that was pasted.

    Returns:
        The rows, in the order their lines come; the row that counts
        lines with no known command word last.
    """
    tracked = _object_lines_a_group_tracks(raw)
    return unread_top_level_rows(
        raw,
        taken=lambda line: line.rstrip() in tracked or _taken(line),
        command_words=_COMMAND_WORDS,
        families=_FAMILIES,
        session_words=_SESSION_WORDS,
    )


#: A statement of the whole SNMP agent: the VRF it runs in, or the list
#: of hosts it answers in a VRF (:func:`_snmp_agent`).
_SNMP_AGENT_RE = re.compile(
    r"^(no[^\S\n]+)?snmp-server[^\S\n]+(vrf|ipv4|ipv6)[^\S\n]+(\S[^\n]*)$",
    re.IGNORECASE | re.MULTILINE,
)


class _SnmpAgent(NamedTuple):
    """Where the SNMP agent of an EOS config answers."""

    #: In the default VRF, the one an output answers in.
    on: bool
    #: In another VRF.
    elsewhere: bool
    #: Whether a list limits who may ask it in the default VRF.
    listed: bool


def _snmp_agent(raw: str) -> _SnmpAgent:
    """What *raw* says of its whole SNMP agent.

    The agent runs in the default VRF as soon as a community or a user
    exists, until ``no snmp-server vrf default``; ``snmp-server vrf
    <name>`` runs it in another; and ``snmp-server {ipv4 | ipv6}
    access-list <list> [vrf <name>]`` names the hosts it answers in a
    VRF, the default one where the line names none (Arista, EOS User
    Manual, "SNMP", as its text is indexed).  A later line holds against
    an earlier one, as commands do.  A list of one address family alone
    is a limit too: what the other family may ask, no reader says.
    """
    vrfs = {_DEFAULT_VRF}
    lists: set[tuple[str, str]] = set()
    for m in ticked(_SNMP_AGENT_RE.finditer(raw)):
        removed, kind, words = bool(m.group(1)), m.group(2).lower(), m.group(3).split()
        if kind == "vrf":
            (vrfs.discard if removed else vrfs.add)(words[0])
        elif words[0].lower() == "access-list":
            named = len(words) > 2 and words[-2].lower() == "vrf"
            entry = (kind, words[-1] if named else _DEFAULT_VRF)
            (lists.discard if removed else lists.add)(entry)
    return _SnmpAgent(
        on=_DEFAULT_VRF in vrfs,
        elsewhere=bool(vrfs - {_DEFAULT_VRF}),
        listed=any(vrf == _DEFAULT_VRF for _family, vrf in lists),
    )


def _what_the_agent_limits(raw: str, snmp: CanonicalSNMP) -> list[str]:
    """Take out of *snmp*, in place, what its agent answers to fewer than
    an output would (:func:`_snmp_agent`), and give the rows.  The
    communities a list or another VRF limits are out already
    (:func:`_parse_snmp_communities`)."""
    agent = _snmp_agent(raw)
    if agent.on:
        rows = every_user_left_out(
            snmp, "snmp-server user",
            "answered only to the hosts of a list over all of SNMP "
            "(snmp-server ipv4 | ipv6 access-list), which the tree has no "
            "form for",
        ) if agent.listed else []
    elif agent.elsewhere:
        rows = agent_in_another_vrf(snmp, "snmp-server vrf")
    else:
        rows = agent_off(
            snmp, "SNMP is switched off on the source (no snmp-server vrf default)",
        )
    return rows + may_be_off_rows(raw, snmp)


def _parse_snmp_communities(
    raw: str,
) -> tuple[list[CanonicalSNMPCommunity], list[str]]:
    """Every ``snmp-server community`` line, one record a string, with
    its access; a community whose line names a view or an ACL is left
    out, and counted in a row (:class:`.._helpers.Communities`).  So is
    every community where a list limits the whole agent, or where it
    answers in a VRF other than the default only (:func:`_snmp_agent`).

    Returns:
        The communities, and the rows for the ones left out.
    """
    communities = Communities(default=False)
    for m in ticked(_SNMP_COMMUNITY_RE.finditer(raw)):
        words = m.group(2).split()
        access, why = community_access(words, _COMMUNITY_RO, _COMMUNITY_RW)
        communities.state(m.group(1), access, why, by=held_by(words))
    agent = _snmp_agent(raw)
    if agent.on and agent.listed:
        communities.set_aside(LISTED_WITH_THE_AGENT)
    elif agent.elsewhere and not agent.on:
        communities.set_aside(ANSWERED_IN_ANOTHER_VRF)
    return communities.read(), communities.rows("snmp-server community")


def parse_intent(raw: str) -> CanonicalIntent:  # noqa: C901
    """Parse Arista EOS ``show running-config`` text into a
    :class:`CanonicalIntent`.

    Raises:
        ParseError: On empty input or input that clearly isn't EOS CLI
            (XML or JSON); if a banner, comment, certificate or script
            body has no ``EOF`` line before the end of the text
            (:func:`without_bodies`); or if the text has no indentation
            and a stanza's body stands at the left margin
            (:func:`_refuse_a_flat_text`).
    """
    if not raw.strip():
        raise ParseError(
            "arista_eos: empty input", snippet="",
        )
    # A body that runs to its own ``EOF`` (a banner, a comment, a
    # certificate, a script) is text, never lines of the config: every
    # reader below -- the shape check and the flat check among them --
    # is given the text with each body's lines empty (a banner whose
    # body begins ``{`` is no JSON).  Then shape sanity — Round-4.2
    # shared helper tolerates leading shell-echo / banner framing on
    # real captures.
    raw = without_bodies(raw)
    shape = detect_input_shape(raw)
    if shape == "xml":
        raise ParseError(
            "arista_eos: input looks like XML, not EOS CLI.",
            snippet=raw.lstrip()[:120],
        )
    if shape == "json":
        raise ParseError(
            "arista_eos: input looks like JSON, not EOS CLI.",
            snippet=raw.lstrip()[:120],
        )
    # A text this parser cannot read by its indentation is refused in
    # words, before any reader makes a record of it.
    _refuse_a_flat_text(raw)
    # Each line in column 0 that no reader below takes is a row, asked
    # before any stanza is taken out so that a row's line number is the
    # line's in the text that was pasted; the rows go after every other.
    top_level = _rows_for_what_no_reader_takes(raw)

    intent = CanonicalIntent(
        source_vendor="arista_eos",
        source_format="cli-arista",
    )
    # A sub-interface whose tag statement is not read whole (a range,
    # a FlexEncap ``encapsulation vlan`` block) is taken out before
    # any reader sees it, and its row says the statement; and so is
    # one that states no tag, which the switch does not bring up
    # (``a_sub_interface_needs_a_tag``), under a left-out row.  The
    # codec's ``parse()`` keeps the rows beside the Tier-3 ones.
    #
    # Before that, a header that names no ONE interface -- a range
    # (``interface Ethernet1-4``), a list, words that are not one name
    # -- has its stanza taken out, and its header line is a row: read
    # as one word, such a header opened no stanza, and nothing said so.
    raw, headers = without_stanzas_of_no_one_interface(raw)
    raw, unread = without_unread_tags(
        raw, _is_tag_statement, _tags_of,
        _port_names.a_sub_interface_needs_a_tag,
    )
    intent.dropped_tier3_sections = [*keyword_stanza_rows(headers), *unread]

    # --- Top-level scalar fields (regex-based, single-pass) ---
    m = _HOSTNAME_RE.search(raw)
    if m:
        intent.hostname = m.group(1)
    # The names of the roles this config defines, each once: an account
    # in one is written with a comment line for the operator, since no
    # output defines it (:mod:`netcanon.migration._roles`).
    intent.roles_defined = list(dict.fromkeys(
        m.group(1) for m in ticked(_ROLE_RE.finditer(raw))
    ))
    # The zone is the last ``clock timezone`` line, the one the switch
    # keeps.  A value that is not a name of the tz database by its
    # shape is a row that names the command and not the value, and the
    # tree holds no zone.
    zones = [z.group(1) for z in _CLOCK_TIMEZONE_RE.finditer(raw)]
    if zones:
        zone = zone_name(zones[-1])
        intent.timezone = zone or ""
        if zone is None:
            intent.dropped_tier3_sections.append(unread_zone_row(
                "clock timezone", "not a name of the tz database",
            ))
    intent.source_version = _extract_version(raw)
    # A server reached in a VRF other than ``default`` is one the tree
    # has no form for: read past its VRF, a management VRF's server
    # was written in the global table on every target.  It is left
    # out, and one row a kind says how many.
    elsewhere: dict[str, dict[tuple[str, str], None]] = {
        "dns": {}, "ntp": {}, "syslog": {},
    }
    for dns_m in _DNS_SERVER_RE.finditer(raw):
        if dns_m.group(1) not in (None, _DEFAULT_VRF):
            elsewhere["dns"][(dns_m.group(1), dns_m.group(2))] = None
            continue
        intent.dns_servers.append(dns_m.group(2))
    m = _DNS_DOMAIN_RE.search(raw)
    if m:
        intent.domain = m.group(1)
    for ntp_m in _NTP_SERVER_RE.finditer(raw):
        if ntp_m.group(1) not in (None, _DEFAULT_VRF):
            elsewhere["ntp"][(ntp_m.group(1), ntp_m.group(2))] = None
            continue
        intent.ntp_servers.append(ntp_m.group(2))
    seen_syslog = set(intent.syslog_servers)
    for syslog_m in _SYSLOG_LINE_RE.finditer(raw):
        # First IP-literal token on the ``logging`` line is the syslog host;
        # non-destination sub-commands carry no IP token.  De-dup, first-seen
        # (``seen_syslog`` set-guard keeps it O(1) per line -- perf review P2).
        token = _first_address(syslog_m.group(1))
        if not token:
            continue
        vrf = vrf_named(syslog_m.group(1).split(), _VRF_WORDS)
        if vrf not in (None, _DEFAULT_VRF):
            elsewhere["syslog"][(vrf, token)] = None
            continue
        if token not in seen_syslog:
            seen_syslog.add(token)
            intent.syslog_servers.append(token)
    intent.dropped_tier3_sections.extend([
        *server_elsewhere_rows(
            "ip name-server", len(elsewhere["dns"]),
            "ip name-server vrf <name> <address>",
        ),
        *server_elsewhere_rows(
            "ntp server", len(elsewhere["ntp"]), "ntp server vrf <name> <host>",
        ),
        *server_elsewhere_rows(
            "logging host", len(elsewhere["syslog"]),
            "logging vrf <name> host <address>",
        ),
    ])
    # A route whose next hop is in another VRF (``egress-vrf``: Arista,
    # "Static Inter-VRF Route") is one the tree has no form for: read
    # with the keyword for its interface it was a route of its own VRF
    # out an interface called ``egress-vrf``.  It is left out, and a row
    # says how many; one that names its own VRF is read.
    elsewhere = 0
    for route_m in _IP_ROUTE_RE.finditer(raw):
        vrf, ip, prefix, egress, next_hop, gw2, distance = route_m.groups()
        if egress is not None and egress != (vrf or "default"):
            elsewhere += 1
            continue
        # A next hop is either an IP literal (gateway) or an interface name
        # (``Null0``, ``Ethernet1`` — an interface/connected route, ubiquitous
        # as a BGP aggregate anchor ``ip route <agg> Null0``).  Route it to the
        # right canonical field instead of dropping the interface form (donor:
        # the identical cisco_iosxe_cli branch).
        gateway = ""
        interface = ""
        if gw2:
            # Two-token ``<iface> <gateway>``: next_hop is the egress
            # interface, gw2 the forwarding address (HEAD-review L1-1).
            interface = next_hop
            gateway = gw2
        else:
            try:
                ipaddress.IPv4Address(next_hop)
                gateway = next_hop
            except ipaddress.AddressValueError:
                interface = next_hop
        # The optional ``vrf <name>`` infix lands on ``route.vrf`` — NOT a
        # routing-instance.  Harvesting a per-VRF route must never conjure a
        # phantom ``CanonicalRoutingInstance`` (that surface comes only from
        # ``vrf instance|definition`` stanzas); the empty-string default keeps
        # global-table routes byte-identical.
        intent.static_routes.append(CanonicalStaticRoute(
            destination=f"{ip}/{prefix}",
            gateway=gateway,
            interface=interface,
            metric=int(distance) if distance else 0,
            vrf=vrf or "",
        ))
    for route_m in _IPV6_ROUTE_RE.finditer(raw):
        vrf, dest, egress, next_hop, gw2, distance = route_m.groups()
        if egress is not None and egress != (vrf or "default"):
            elsewhere += 1
            continue
        # Same gateway-or-interface split as the v4 branch.
        gateway = ""
        interface = ""
        if gw2:
            # Two-token ``<iface> <v6-gateway>`` (HEAD-review L1-1).
            interface = next_hop
            gateway = gw2
        else:
            try:
                ipaddress.IPv6Address(next_hop)
                gateway = next_hop
            except ipaddress.AddressValueError:
                interface = next_hop
        intent.static_routes.append(CanonicalStaticRoute(
            destination=dest,
            gateway=gateway,
            interface=interface,
            metric=int(distance) if distance else 0,
            vrf=vrf or "",
        ))
    intent.dropped_tier3_sections.extend(next_hop_elsewhere_rows(
        "ip route", elsewhere,
        "ip route [vrf <name>] <prefix> egress-vrf <name> <next hop>",
    ))

    # --- VARP system-wide MAC (Wave C) -------------------------------
    # ``ip virtual-router mac-address 00:1c:73:00:dc:01`` — top-level
    # one-line directive that anchors EVERY VARP virtual-IP on the
    # device.  Stored canonical in colon-hex (the Arista/Junos native
    # form; cross-vendor renderers re-emit as dotted-triplet on
    # IOS-XE / NX-OS).  Multiple lines collapse to last-write-wins
    # (the EOS commit-time validator only accepts one anyway).
    mac_m = _GLOBAL_VARP_MAC_RE.search(raw)
    if mac_m:
        intent.anycast_gateway_mac = mac_m.group(1).strip().lower()

    # --- SNMP block (single CanonicalSNMP assembled from lines) ---
    snmp = CanonicalSNMP()
    snmp_hit = False
    snmp.communities, community_rows = _parse_snmp_communities(raw)
    intent.dropped_tier3_sections.extend(community_rows)
    if snmp.communities:
        snmp_hit = True
    m = _SNMP_LOCATION_RE.search(raw)
    if m:
        snmp.location = m.group(1).strip().strip('"')
        snmp_hit = True
    m = _SNMP_CONTACT_RE.search(raw)
    if m:
        snmp.contact = m.group(1).strip().strip('"')
        snmp_hit = True
    # Each host with the community its line sends it, or the v3 user
    # it is sent notifications as.
    for host_m in ticked(_SNMP_HOST_RE.finditer(raw)):
        host = host_line_trap_host(
            host_m.group(1), host_m.group(2), default_vrf=_DEFAULT_VRF,
        )
        if host is None:
            continue
        snmp.trap_hosts.append(host)
        snmp_hit = True
    # SNMPv3 users — seven-group regex.  priv token normalises
    # via the (priv_proto, priv_bits) pair: ``aes`` + ``None`` →
    # aes128 (EOS default); ``aes`` + ``128`` → aes128 (Cisco-
    # style paste); ``aes128`` → aes128 (EOS native single-token);
    # ``aes192`` / ``aes256`` preserve bits.  ``des`` / ``3des``
    # ignore the bits group if present (unusual but tolerated).
    from ..._usm_keys import LOCALISED  # lazy: policy module
    for v3_m in _SNMP_V3_USER_RE.finditer(raw):
        name, group, engine, auth_p, auth_pw, priv_p, priv_bits, priv_pw = (
            v3_m.groups()
        )
        # The ENGINE clause says the key is already localised against that
        # engine ID; without it the slot holds a passphrase EOS derives from.
        kind = LOCALISED if engine else ""
        priv_norm = ""
        if priv_p:
            priv_low = priv_p.lower()
            if priv_low == "aes":
                priv_norm = f"aes{priv_bits}" if priv_bits else "aes128"
            else:
                priv_norm = priv_low
        snmp.v3_users.append(CanonicalSNMPv3User(
            name=name,
            group=group,
            auth_protocol=(auth_p or "").lower(),
            auth_passphrase=auth_pw or "",
            auth_kind=kind,
            priv_protocol=priv_norm,
            priv_passphrase=priv_pw or "",
            priv_kind=kind,
            engine_id=engine or "",
        ))
    if snmp.v3_users:
        snmp_hit = True
    # A user whose group restricts it to a view, an ACL or a context is
    # left out, with every trap host sent as it, and counted in a row
    # (:class:`.._helpers.V3Groups`).
    # Then what the whole agent answers to fewer than an output would.
    user_rows = v3_groups_of(raw).keep(snmp, "snmp-server user")
    user_rows += _what_the_agent_limits(raw, snmp)
    if user_rows:
        intent.dropped_tier3_sections.extend(user_rows)
        snmp_hit = not says_nothing(snmp)
    if snmp_hit:
        intent.snmp = snmp

    # --- Usernames ---
    default_role = _role_of_an_account_with_none(raw)
    for u_m in _USERNAME_RE.finditer(raw):
        name = u_m.group("name")
        priv_str = u_m.group("priv")
        role = u_m.group("role") or default_role
        pwmode = u_m.group("pwmode") or ""
        priv = int(priv_str) if priv_str else 1
        hashed = ""
        if pwmode.startswith("secret"):
            # ``secret sha512 $6$...`` or ``secret 5 $1$...``.
            # Use a single-split so the hash blob (which contains
            # ``$`` / ``/`` / ``.`` internally) stays intact.
            parts = pwmode.split(None, 2)
            if len(parts) == 3:
                alg = parts[1]
                # Store as ``arista:<alg>:<hash>`` with COLON
                # separation — the colon is our canonical
                # interior delimiter and doesn't appear in any
                # real EOS hash (they're base64-ish: alnum + .
                # + / + $).  Type 0 is the password as typed (EOS
                # hashes it), which the shared policy calls
                # ``plaintext``: tagged ``0`` it was an algorithm no
                # target takes, and EOS refused its own account.
                if alg == "0":
                    alg = "plaintext"
                hashed = f"arista:{alg}:{parts[2]}"
        intent.local_users.append(CanonicalLocalUser(
            name=name,
            privilege_level=priv,
            hashed_password=hashed,
            role=role,
        ))

    # --- RADIUS servers (Tier 2) ---
    # Arista accepts the Cisco-derived one-liner form
    # ``radius-server host <ip> [auth-port N] [acct-port N]
    # [key SECRET]``.  Round-trip with the matching render path —
    # host is positional, remaining clauses are order-tolerant.
    for rad_m in _RADIUS_SERVER_RE.finditer(raw):
        host = rad_m.group(1)
        rest = rad_m.group(2) or ""
        auth_port = 1812
        acct_port = 1813
        key = ""
        ap = _RADIUS_AUTH_PORT_RE.search(rest)
        if ap:
            try:
                auth_port = int(ap.group(1))
            except ValueError:
                pass
        cp = _RADIUS_ACCT_PORT_RE.search(rest)
        if cp:
            try:
                acct_port = int(cp.group(1))
            except ValueError:
                pass
        km = _RADIUS_KEY_RE.search(rest)
        if km:
            key = _radius_key(
                km.group(1) or "",
                km.group(2) if km.group(2) is not None else km.group(3),
            )
        intent.radius_servers.append(CanonicalRADIUSServer(
            host=host, key=key,
            auth_port=auth_port, acct_port=acct_port,
        ))

    # --- VRF declarations (GAP 6 + #21) — ``vrf instance|definition <name>``
    #     stanzas create CanonicalRoutingInstance records, harvesting the
    #     stanza BODY (rd / description / route-target) so a legacy
    #     ``vrf definition`` RD isn't silently lost.  The router-bgp pass
    #     below merges by name on top (its RD wins where present).
    intent.routing_instances.extend(_parse_vrf_stanzas(raw))

    # --- Interface + VLAN + Vxlan stanzas (line-scan with
    #     current-stanza tracking, same pattern as cisco_iosxe_cli) ---
    _parse_stanzas(raw, intent)

    # --- DHCP server (Tier 2): the subnets of ``dhcp server [vrf <name>]``
    #     as pools, each on the interface with ``dhcp server ipv4`` that
    #     holds an address of it -- from the interfaces read above
    #     (:mod:`.dhcp_pools`, which cites Arista's manual and AVD).
    intent.dhcp_servers, pool_rows, pools_left_out = pools_of(
        read_dhcp(raw.splitlines(), _interface_named), intent.interfaces,
    )
    intent.dropped_tier3_sections.extend(pool_rows)
    intent.dropped_tier3_sections.extend(
        left_out_rows(pools_left_out, rest="disabled"),
    )
    intent.dropped_tier3_sections.extend(top_level)

    # SVI fold: ``interface Vlan<N> / ip address ...`` lines carry
    # the Layer-3 surface for VLAN <N>.  VLAN-centric renderers
    # (Aruba AOS-S, OPNsense) read the L3 off
    # ``CanonicalVlan.ipv4_addresses``, not off the sibling
    # interface, so without this fold the SVI IP silently drops on
    # cross-vendor render.  Mirrors the same call in
    # ``cisco_iosxe_cli/parse.py``.  See translator-plans.txt BUG 1.
    #
    # Ordering (round-trip fix, 2026-06): the fold runs BEFORE
    # ``_parse_router_bgp`` so the EVPN MAC-VRF name derivation
    # (``router bgp / vlan N`` -> CanonicalRoutingInstance named after
    # its CanonicalVlan) sees the SAME vlan names on the
    # source parse and the rendered-output re-parse.  Previously the
    # fold ran AFTER _parse_router_bgp, so a description-only SVI had no
    # VLAN record yet on the source parse (MAC-VRF fell back to the
    # synthetic ``VLAN<id>`` name) while the re-parse saw the
    # render-emitted ``vlan N name <desc>`` stanza and keyed off the
    # folded name -> routing_instances drifted + collapsed (20->18 on
    # the AVD kitchen-sink capture).
    from ...canonical.transforms import (
        project_svi_to_vlan,
        project_switchport_to_vlan,
        switchport_declared_vlan_ids,
    )
    project_svi_to_vlan(intent)

    # EOS VLAN names are whitespace-tokenised (no spaces permitted); the
    # render path collapses each whitespace run in ``name`` to a single
    # underscore (see ``render.py`` "VLANs" block).  Apply the SAME
    # normalisation here so the canonical name produced by parse already
    # equals what render will emit -- otherwise an SVI-description-folded
    # name like ``SVI Description`` round-trips unstably (parse
    # ``SVI Description`` -> render ``SVI_Description`` -> re-parse
    # ``SVI_Description``).  Real ``vlan N name X`` stanzas are already
    # single-token, so this is a no-op for them.
    for _vlan in intent.vlans:
        if _vlan.name:
            _vlan.name = re.sub(r"\s+", "_", _vlan.name.strip())

    # --- router bgp <asn> / vrf <name> / rd + route-target (GAP 6) ---
    _parse_router_bgp(raw, intent)

    # Bug 3 transpose: mirror per-port switchport state into the
    # VLAN-centric tagged_ports / untagged_ports lists so VLAN-
    # centric renderers (Aruba, OPNsense) can emit the membership.
    # Without this, per-interface `switchport access vlan 20` /
    # `switchport trunk allowed vlan 11,20` never reaches the
    # target config.  See translator-plans.txt BUG 3.
    #
    # Phantom-VLAN guard (Phase 4b Wave 7c-C): mirrors the
    # cisco_iosxe_cli pattern.  ``project_switchport_to_vlan``
    # synthesises bare :class:`CanonicalVlan` records for any VID
    # referenced by a ``switchport ... vlan`` line that didn't have
    # a matching top-level ``vlan <N>`` stanza (or SVI).  On a
    # cross-vendor pass from a source that already pruned phantoms
    # (Cisco IOS-XE), a wide ``switchport trunk allowed vlan``
    # range on the rendered Arista output silently re-inflates the
    # canonical VLAN table on round-trip parse.  Snapshot the
    # legitimate VLAN ids BEFORE projection, then prune any VLAN
    # whose id wasn't in the snapshot AFTER.  ``trunk_allowed_vlans``
    # on the per-interface side is not touched; the L2 attribute
    # round-trips back out unchanged.
    # Keep every VID the switchport config declares: access / native
    # singles (an EOS ``switchport access vlan 20`` whose VLAN has no
    # ``vlan 20`` stanza), plus the members of any ``switchport trunk
    # allowed`` list narrow enough to be a specific declaration.  Only
    # VIDs appearing solely in a WIDE range are dropped as phantoms.
    # See ``canonical.transforms.switchport_declared_vlan_ids``.
    legitimate_vlan_ids = (
        {v.id for v in intent.vlans} | switchport_declared_vlan_ids(intent)
    )
    project_switchport_to_vlan(intent, keep=legitimate_vlan_ids)
    intent.vlans = [v for v in intent.vlans if v.id in legitimate_vlan_ids]

    # The VTEP's source interface sends from its first address: the
    # address a target that states one (AOS-CX, VyOS) writes.
    vtep_source_by_its_interface(intent)

    logger.debug(
        "arista_eos parsed: hostname=%r ifaces=%d vlans=%d "
        "vxlan_vnis=%d vrfs=%d routes=%d lags=%d users=%d "
        "snmp=%s (input=%d chars)",
        intent.hostname,
        len(intent.interfaces),
        len(intent.vlans),
        len(intent.vxlan_vnis),
        len(intent.routing_instances),
        len(intent.static_routes),
        len(intent.lags),
        len(intent.local_users),
        "yes" if intent.snmp else "no",
        len(raw),
    )
    return intent


# ---------------------------------------------------------------------------
# Stanza walkers
# ---------------------------------------------------------------------------


def _parse_stanzas(raw: str, intent: CanonicalIntent) -> None:
    """Line-scanner for interface + vlan stanzas.

    Both stanza types are delimited by ``!`` in column 0 or by the
    next top-level keyword (``interface ``, ``vlan ``, ``router ``,
    etc.).  EOS indents sub-commands with 3 spaces (not Cisco's 1 or
    tab); matching is whitespace-tolerant, and every indented line of
    an open stanza is the stanza's, at any depth.  EOS places a line by
    the mode it is typed in, not by its indentation, so no depth here
    would tell a submode's line from the stanza's own: a line this
    reader takes, typed inside a submode of an interface (``tx-queue``,
    ``evpn ethernet-segment``), is read as the interface's (no Arista
    printout shows one there).  An empty line closes nothing.
    """
    iface_by_name: dict[str, CanonicalInterface] = {}
    # Track pending LAG member ↔ channel-group bindings so we
    # can reverse-link after interfaces are materialised.
    lag_members: dict[int, list[str]] = {}
    # Per-channel LACP mode captured from ``channel-group N mode <X>`` so it
    # round-trips instead of defaulting to "active" (audit bb47f21 T0-1).
    lag_modes: dict[int, str] = {}
    once = Uniques()
    # What each interface states about its trunk, by its name (this
    # parser keeps one record a name).  A trunk that states no list
    # gets its platform's once the scan is over -- where the
    # interface says it is a trunk.  Such a trunk, where it states no
    # native VLAN, gets the platform's then, too, unless the text
    # says the native VLAN is sent tagged: ``vlan dot1q tag native``
    # for every trunk, ``switchport trunk native vlan tag`` for one.
    trunks = TrunksByName("arista_eos", parse_ids=_expand_vlan_list)
    # Each ``ip|ipv6 virtual-router address`` line, by interface: bound
    # to an address of the interface once the scan is over, so that
    # the order of the lines does not matter.
    varp: dict[str, list[tuple[str, list[str]]]] = {}
    unread_ends: dict[str, dict[str, None]] = {}
    borrowed = Unnumbered()
    vrrp_said = _VrrpSaid()
    modes = ModesNotHeld(
        "the port is read without its mode line (on EOS an access "
        "port, where it states an access VLAN)"
    )
    if tags_every_native_vlan(raw):
        trunks.native_is_tagged()
    # GAP-EVPN-2: switch-level VXLAN settings are captured inside
    # ``interface Vxlan1`` but apply globally to every CanonicalVxlan
    # record produced from that stanza.  Stash them as parse-time
    # locals; the per-VNI population code patches them onto each
    # record at append-time, and a post-pass normalises any records
    # that landed before the source-interface line was seen.
    vxlan_state: dict[str, Any] = {
        "source_interface": "",
        "udp_port": 4789,
        "records": [],     # list of CanonicalVxlan records emitted from THIS Vxlan stanza
        # The records a later ``vxlan source-interface`` / ``vxlan
        # udp-port`` line still has to reach: the ones made before any
        # source interface was seen, and the ones still on the default
        # port.  Kept apart so that such a line reads those and not
        # every record there is -- a stanza header repeated N times
        # otherwise re-read N stanzas' records N times.
        "unsourced": [],
        "at_default_port": [],
        # ``vxlan vrf <name> vni <N>`` finds its routing instance here.
        "instances": GrowingIndex(lambda: intent.routing_instances, lambda ri: ri.name),
    }

    current_iface: CanonicalInterface | None = None
    current_vlan: CanonicalVlan | None = None

    lines = raw.splitlines()
    for raw_line in ticked(lines):
        line = raw_line.rstrip()
        stripped = line.strip()
        if not stripped:
            # An empty line is no command: it closes nothing.
            continue
        if stripped.startswith("!"):
            # An INDENTED comment (``   ! review: ...``) is a comment WITHIN
            # the open stanza, NOT an end-of-stanza delimiter.  The render
            # emits these for un-translatable attributes (e.g. an HSRP group
            # on an EOS interface, which EOS can't represent), and one can
            # sit BEFORE a real sub-command line such as ``mtu 2000``.  Only
            # a column-0 ``!`` is the genuine section delimiter; treating an
            # indented ``!`` as one silently dropped every sub-command after
            # it on reparse (``mtu`` / ``no switchport`` / … lost).  Skip the
            # comment and keep the stanza open.
            if line.startswith((" ", "\t")) and stripped.startswith("!"):
                continue
            # End-of-stanza delimiter.  Close whichever is open.
            current_iface = None
            current_vlan = None
            continue

        # Header matches only at column 0 (no leading whitespace)
        # — EOS sub-commands are all indented.
        if not line.startswith((" ", "\t")):
            # Possible new top-level stanza.  Close anything open
            # from the previous stanza first.
            name = _interface_named(line)
            vlan_m = _VLAN_HEADER_RE.match(line)
            if name is not None:
                # GAP 6: Vxlan<N> is a VXLAN config container, not
                # a real interface.  Its sub-commands populate
                # CanonicalVxlan records via _apply_iface_subcommand,
                # but we don't materialise a CanonicalInterface for
                # it — render rebuilds the stanza from
                # tree.vxlan_vnis + tree.routing_instances[].l3_vni.
                if name.lower().startswith("vxlan"):
                    # Still track as current_iface so indented
                    # ``vxlan ...`` sub-lines dispatch correctly,
                    # but use a throwaway sentinel interface that
                    # never joins tree.interfaces.
                    sentinel = CanonicalInterface(name=name, enabled=True)
                    sentinel.interface_type = _infer_iface_type(name)
                    current_iface = sentinel
                    current_vlan = None
                    continue
                iface = iface_by_name.get(name)
                if iface is None:
                    iface = CanonicalInterface(
                        name=name, enabled=True,
                    )
                    iface.interface_type = _infer_iface_type(name)
                    iface_by_name[name] = iface
                    intent.interfaces.append(iface)
                current_iface = iface
                current_vlan = None
                continue
            if vlan_m:
                vid = int(vlan_m.group(1))
                vlan = CanonicalVlan(id=vid, name="")
                intent.vlans.append(vlan)
                current_vlan = vlan
                current_iface = None
                continue
            # Any other top-level stanza closes context.  The
            # scanner continues so regex-based top-level lines
            # (``ip route`` etc.) are ignored here — they were
            # picked up by the earlier regex pass.
            current_iface = None
            current_vlan = None
            continue

        # Indented = sub-command of the currently-open stanza.
        if current_iface is not None:
            if borrowed.line(current_iface.name, stripped):
                continue
            _apply_iface_subcommand(
                current_iface, stripped, lag_members, lag_modes, intent,
                vxlan_state, once, trunks, varp, unread_ends, vrrp_said,
                modes,
            )
        elif current_vlan is not None and stripped.startswith("name "):
            current_vlan.name = stripped.split(None, 1)[1].strip()

    # A trunk with no allowed line carries what the platform's trunk
    # carries by default -- every VLAN on EOS -- and the list says so.
    # An empty list is a trunk that allows NO VLAN (``switchport trunk
    # allowed vlan none``, or a ``remove`` that left nothing).  A port
    # with trunk lines and no ``switchport mode trunk`` is no trunk
    # (EOS keeps such a line on an access port without acting on it),
    # and keeps the list its lines state.  And a trunk that states no
    # native VLAN has the platform's, VLAN 1, where its list holds it:
    # given after the list, and before the ports are put on the VLANs'
    # member lists.
    for iface in iface_by_name.values():
        trunks.made(iface.name, iface)
    trunks.settle()
    intent.dropped_tier3_sections.extend(
        _bind_virtual_router_addresses(iface_by_name, varp)
    )
    intent.dropped_tier3_sections.extend(_unread_end_rows(unread_ends))
    intent.dropped_tier3_sections.extend(borrowed.rows())
    borrowed.stay_routed(intent.interfaces)
    intent.dropped_tier3_sections.extend(
        _tracked_objects_resolved(raw, vrrp_said, once)
    )
    intent.dropped_tier3_sections.extend(modes.rows())
    _vrrp_versions_settled(intent.interfaces)

    # GAP-EVPN-2 post-pass: stamp every CanonicalVxlan record we
    # produced with the switch-level source-interface + udp-port we
    # observed.  Records appended BEFORE the source-interface line
    # was scanned (legal — operators sometimes put VNI mappings
    # ahead of the global config) get back-patched here.
    if vxlan_state["records"]:
        si = vxlan_state["source_interface"]
        up = vxlan_state["udp_port"]
        for rec in vxlan_state["records"]:
            # Don't overwrite a value already set on this record
            # (defensive — repeated parses or unusual ordering).
            if si and not rec.source_interface:
                rec.source_interface = si
            if up and rec.udp_port == 4789:
                rec.udp_port = up

    # Reverse-link LAG members.  For each channel-group binding
    # captured during the pass, synthesise the LAG if the child
    # interfaces named it — EOS doesn't require a standalone
    # ``interface Port-ChannelN`` stanza.
    # Index by name once so the per-channel-group merge is O(1), not the
    # O(D**2) rescan of the growing intent.lags a ``next()`` scan incurred
    # (2026-07-06 review MEDIUM #31).  Pre-seeding from intent.lags keeps the
    # defensive else-branch semantics byte-identical.
    lags_by_name: dict[str, CanonicalLAG] = {lag.name: lag for lag in intent.lags}
    for chan_id, members in lag_members.items():
        lag_name = f"Port-Channel{chan_id}"
        existing = lags_by_name.get(lag_name)
        if existing is None:
            new_lag = CanonicalLAG(
                name=lag_name,
                members=sorted(set(members)),
                mode=lag_modes.get(chan_id, "active"),
            )
            intent.lags.append(new_lag)
            lags_by_name[lag_name] = new_lag
        else:
            existing.members = sorted(set(existing.members + members))
            if chan_id in lag_modes:
                existing.mode = lag_modes[chan_id]
        # Reverse-link on each member interface.
        for member in members:
            m_iface = iface_by_name.get(member)
            if m_iface is not None and m_iface.lag_member_of is None:
                m_iface.lag_member_of = lag_name


def _section_depths(lines: list[str]) -> list[int]:
    """The depth of each ``router bgp`` section's own lines, in the order
    of the sections: the shallowest indentation of any line of the
    section that is not empty, a ``!`` or a comment.  A section ends
    where :func:`_parse_router_bgp` ends it, at a line in column 0 that
    is not a ``!`` or a comment.  A section with no indented line has
    no depth that is asked (``sys.maxsize``).
    """
    depths: list[int] = []
    in_bgp = False
    for raw_line in ticked(lines):
        stripped = raw_line.strip()
        if not stripped:
            continue
        if _ROUTER_BGP_RE.match(raw_line):
            in_bgp = True
            depths.append(sys.maxsize)
            continue
        if stripped.startswith("!"):
            continue
        if not raw_line.startswith((" ", "\t")):
            in_bgp = False
            continue
        if in_bgp:
            depths[-1] = min(depths[-1], _indent(raw_line))
    return depths


def _parse_router_bgp(raw: str, intent: CanonicalIntent) -> None:
    """Parse ``router bgp <asn> / vrf <name> / rd <rd> /
    route-target import|export|both <rt>`` — VRF metadata — AND
    ``router bgp <asn> / vlan <N> / rd ... / route-target ...``
    — the per-VLAN EVPN MAC-VRF binding form (GAP-EVPN-1).
    BGP neighbor/address-family details stay parse-and-ignore.

    The section is read by RELATIVE depth, so that any indentation --
    EOS's own 3 spaces a level, tabs, 2 or 4 spaces -- reads alike.
    The section's own lines are at the SHALLOWEST indentation of any of
    its lines (:func:`_section_depths`, one pass before this one), so a
    first line indented deeper than the rest is not the section's
    depth.  There, ``vrf <name>``, ``vlan <N>``, ``vlan-aware-bundle
    <name>`` and ``address-family ...`` each open a block; only the
    first two are read.  A ``vrf`` or ``vlan`` line deeper than that is
    no block of the section (a VLAN of a bundle is not a MAC-VRF): a
    block's header stands at the section's own depth.  A block's body
    is every line deeper than its header, up to the next line at the
    section's own depth.  A ``!`` closes nothing: as EOS prints the
    section, a ``!`` comes before a sibling block at its own depth, and
    a block's own lines may follow a ``!`` that ends a submode of it
    (``address-family`` in a ``vrf``).  An empty line is no command,
    and closes nothing either.  The section ends at a line in column 0
    that is not a ``!`` or a comment.

    A ``vlan <N>`` block is a routing instance of its own, of type
    ``mac-vrf``, found by its VLAN's id and never by a name: EOS gives
    it none, and a VLAN is often called after its VRF.  It is named
    when the last section has been read
    (:func:`~netcanon.migration._routing_instances.name_vlan_instances`):
    after its VLAN (the ``vlan <N>`` / ``name <NAME>`` stanza), or
    ``VLAN<N>`` where that name is not this VLAN's alone.
    """
    in_bgp = False
    once = Uniques()
    # Renamed from current_vrf — now tracks both VRF and MAC-VRF
    # contexts with the same RD/RT machinery.  None in a block this
    # parser does not read, and between blocks.
    current_ri: CanonicalRoutingInstance | None = None
    lines = raw.splitlines()
    # The indentation of each section's own lines, in order, and the
    # open section's.
    depths = _section_depths(lines)
    sections = 0
    section_indent = 0
    # A ``vrf`` or ``vlan`` line finds its record by key.  Scanned for,
    # one line per VRF or VLAN cost the square of them.
    vrfs = GrowingIndex(
        lambda: intent.routing_instances, lambda ri: (ri.instance_type, ri.name),
    )
    of_vlan: dict[int, CanonicalRoutingInstance] = {}
    for raw_line in ticked(lines):
        stripped = raw_line.strip()
        if not stripped:
            # An empty line is no command: it closes nothing.
            continue
        # Top-level ``router bgp <asn>`` opens the section.
        if _ROUTER_BGP_RE.match(raw_line):
            in_bgp = True
            current_ri = None
            section_indent = depths[sections]
            sections += 1
            continue
        if stripped.startswith("!"):
            # A ``!`` (or a comment) closes nothing, at any depth.
            continue
        # Another top-level stanza closes router-bgp.
        if not raw_line.startswith((" ", "\t")):
            in_bgp = False
            current_ri = None
            continue
        if not in_bgp:
            continue
        width = _indent(raw_line)
        if width <= section_indent:
            # A line of the section's own (no line of it is shallower):
            # whatever block was open has ended.  It opens another, or
            # it is a setting of the section's.
            current_ri = None
            if stripped.startswith("vrf "):
                vrf_name = stripped.split(None, 1)[1].strip()
                current_ri = vrfs.get(("vrf", vrf_name))
                if current_ri is None:
                    # ``router bgp X / vrf Y`` declares a VRF context
                    # even if no standalone ``vrf instance Y`` was
                    # seen upstream — create one so RD/RTs don't get
                    # dropped.
                    current_ri = CanonicalRoutingInstance(name=vrf_name)
                    intent.routing_instances.append(current_ri)
                continue
            # GAP-EVPN-1: ``vlan <N>`` opens a per-VLAN EVPN MAC-VRF
            # binding block.  Only at the section's own depth: deeper,
            # ``vlan <N>`` is a line of a ``vlan-aware-bundle`` block,
            # not a MAC-VRF.
            m_vlan = _VLAN_HEADER_RE.match(stripped)
            if m_vlan:
                try:
                    vid = int(m_vlan.group(1))
                except ValueError:
                    continue
                current_ri = of_vlan.get(vid)
                if current_ri is None:
                    current_ri = CanonicalRoutingInstance(
                        name=f"VLAN{vid}", instance_type="mac-vrf",
                    )
                    of_vlan[vid] = current_ri
                    intent.routing_instances.append(current_ri)
            # ``vlan-aware-bundle <name>`` and ``address-family ...``
            # open blocks this parser does not read; any other line is
            # a setting of the section's.
            continue
        # Deeper = a line of the open ``vrf <name>`` or ``vlan <N>``
        # block, or of a block this parser does not read.
        if current_ri is None:
            continue
        if stripped.startswith("rd "):
            parts = stripped.split(None, 1)
            if len(parts) >= 2:
                current_ri.route_distinguisher = parts[1].strip()
            continue
        if target := _ROUTE_TARGET_RE.fullmatch(" ".join(stripped.split())):
            if target[1] != "export":
                once.add(current_ri.rt_imports, target[2])
            if target[1] != "import":
                once.add(current_ri.rt_exports, target[2])
            continue
        # ``redistribute learned`` / ``redistribute connected`` —
        # parse-and-ignore.  Future enrichment under
        # CanonicalRoutingInstance.redistribute_*.
    name_vlan_instances(intent, of_vlan)


def _is_tag_statement(statement: str) -> bool:
    """Whether *statement* is a sub-interface's tag statement:
    ``encapsulation dot1q ...``, or ``encapsulation vlan``, which opens
    a FlexEncap block ("Flexible Interface Encapsulation", Arista TOI)
    whose ``client`` / ``network`` lines the tree has no form for."""
    words = statement.split(None, 2)
    return (
        len(words) >= 2
        and words[0].lower() == "encapsulation"
        and words[1].lower() in ("dot1q", "vlan")
    )


def _tags_of(statement: str) -> Tags | None:
    """The tags of an EOS tag statement, read whole, else ``None``.

    ``encapsulation dot1q vlan <outer>`` and ``encapsulation dot1q vlan
    <outer> inner <inner>`` (the FlexEncap TOI's own example is
    ``encapsulation dot1q vlan 10 inner 20``), and the bare
    ``encapsulation dot1q <outer>`` this parser has always tolerated.
    """
    words = statement.split()
    if [w.lower() for w in words[:2]] != ["encapsulation", "dot1q"]:
        return None
    if len(words) == 3:
        outer = a_tag(words[2])
        return None if outer is None else (outer, None)
    if len(words) < 4 or words[2].lower() != "vlan":
        return None
    outer = a_tag(words[3])
    if outer is None:
        return None
    if len(words) == 4:
        return (outer, None)
    if len(words) == 6 and words[4].lower() == "inner":
        inner = a_tag(words[5])
        if inner is not None:
            return (outer, inner)
    return None


#: How many interfaces a row names before it says ``...``.
_NAMED_IN_A_ROW = 3


def _bind_virtual_router_addresses(
    iface_by_name: dict[str, CanonicalInterface],
    varp: dict[str, list[tuple[str, list[str]]]],
) -> list[str]:
    """Put each ``ip|ipv6 virtual-router address`` on the address it serves.

    The classic EOS VARP form gives an SVI its own address and, on a
    line of its own, the gateway address its hosts use (``ip address
    10.0.0.2/24`` then ``ip virtual-router address 10.0.0.1``;
    Arista's AVD writes one such line a value, after the interface's
    own addresses).  The tree holds that as the gateway
    (``virtual_gateway_address``) of the interface's own address
    whose subnet holds it -- the shape a Junos ``virtual-gateway-
    address`` is read into.  A value with a length must match the
    address's.  Up to 0.8.2 no such line was read and nothing said
    so: the gateway was in no output, EOS included.

    Args:
        iface_by_name: the interfaces the stanza reader made.
        varp: each line's family (``ip`` or ``ipv6``) and the words
            after ``address``, by interface name.

    Returns:
        A row a family for the lines no address of their interface
        takes (a value outside its subnets, a second value for one
        address, a value that is not one address), naming the first
        few interfaces and counting them all, never a value.
    """
    unbound: dict[str, dict[str, None]] = {"ip": {}, "ipv6": {}}
    for name, lines in ticked(varp.items()):
        iface = iface_by_name.get(name)
        free: dict[str, tuple[list[int], dict[tuple[int, str], list[Any]]]] = {}
        for family, rest in ticked(lines):
            if iface is None or not _bind_one_gateway(iface, family, rest, free):
                unbound[family][name] = None
    rows = []
    for family, names in unbound.items():
        if not names:
            continue
        listed = list(names)
        shown = ", ".join(listed[:_NAMED_IN_A_ROW])
        if len(listed) > _NAMED_IN_A_ROW:
            shown += ", ..."
        rows.append(
            f"interface {family} virtual-router address: a gateway of "
            f"{len(listed)} interface(s) ({shown}) is on no address of its "
            "own, and is not read"
        )
    return rows


def _read_tunnel_end(
    iface: CanonicalInterface,
    words: list[str],
    unread_ends: dict[str, dict[str, None]] | None,
) -> None:
    """Read a ``tunnel source`` or ``tunnel destination`` line.

    The forms are the ones Arista's AVD writes, after ``tunnel mode``:
    ``tunnel source interface <name>``, ``tunnel source <address>`` and
    ``tunnel destination <address>``.  A source is an interface or an
    address, so a line of one clears the other; a later line of the
    same end replaces an earlier one, as on the switch.  Any other form
    (a host name, a word that is not an address) is not read, and is
    said in a row (:func:`_unread_end_rows`), never left out in
    silence.  Up to 0.8.2 neither line was read, and a tunnel came out
    with no ends in a job that said ``completed``.

    Args:
        iface: The interface the line is in.
        words: The line's words after ``tunnel``.
        unread_ends: Interface names by statement, for the rows; a
            caller that has none may leave it out.
    """
    end = words[0].lower()
    if end == "source" and len(words) == 3 and words[1].lower() == "interface":
        iface.tunnel_source_interface = words[2]
        iface.tunnel_source_address = ""
        return
    if len(words) == 2 and _is_an_address(words[1]):
        if end == "source":
            iface.tunnel_source_address = words[1]
            iface.tunnel_source_interface = ""
        else:
            iface.tunnel_destination = words[1]
        return
    if unread_ends is not None:
        unread_ends.setdefault(f"tunnel {end}", {})[iface.name] = None


def _is_an_address(word: str) -> bool:
    """Whether *word* is an IPv4 or an IPv6 address."""
    try:
        ipaddress.ip_address(word)
    except ValueError:
        return False
    return True


#: A ``tunnel mode`` the tree holds, by its words, as the tree's kind.
#: Any other is a row (:func:`_unread_end_rows`).
_TUNNEL_MODES = {"gre": "gre", "ipip": "ipip", "ipsec": "ipsec", "vxlan": "vxlan"}


def _unread_end_rows(unread_ends: dict[str, dict[str, None]]) -> list[str]:
    """One row of ``dropped_tier3_sections`` for each end of a tunnel,
    or its mode, stated in a form that is not read: the statement, the
    first few interfaces and how many there are, never a value."""
    rows = []
    for statement, names in unread_ends.items():
        listed = list(names)
        shown = ", ".join(listed[:_NAMED_IN_A_ROW])
        if len(listed) > _NAMED_IN_A_ROW:
            shown += ", ..."
        rows.append(
            f"interface {statement}: {len(listed)} interface(s) ({shown}) "
            "state it in a form this parser does not read, so the tunnel is "
            "translated without it"
        )
    return rows


class _VrrpSaid:
    """What the ``vrrp`` lines of the interfaces state that the tree
    does not hold, for the rows (:func:`_vrrp_rows`), and the objects
    the groups track, for :func:`_tracked_objects_resolved`."""

    def __init__(self) -> None:
        #: Group names (``Vlan30 vrrp 10``) by kind (:data:`_VRRP_WHY`).
        self.rows: dict[str, dict[str, None]] = {}
        #: Each ``tracked-object`` line: its group, the group's name,
        #: the object and the decrement the line states, if any.
        self.objects: list[tuple[CanonicalVRRPGroup, str, str, int | None]] = []
        #: The groups whose primary address has been read, and the
        #: secondary ones of each (:meth:`address`).
        self._primaries: set[str] = set()
        self._secondaries: dict[str, set[str]] = {}

    def say(self, kind: str, where: str) -> None:
        """Name the group *where* in the row of *kind*."""
        self.rows.setdefault(kind, {})[where] = None

    def address(
        self, group: CanonicalVRRPGroup, where: str, ip: str, *, secondary: bool,
    ) -> None:
        """Hold *ip* for *group*, named *where*: the primary address
        first, whatever the order of the lines, then each secondary
        one, once.

        A group has one primary address, and a later ``vrrp <id>
        ipv4`` line replaces it (Arista, "vrrp ipv4": "subsequent vrrp
        ipv4 commands reassign the virtual router's primary IP
        address").  Up to 0.8.2 both were held, and a ``secondary``
        line was read by nothing.
        """
        if secondary:
            held = self._secondaries.setdefault(where, set())
            if ip not in held:
                held.add(ip)
                group.virtual_ips.append(ip)
        elif where in self._primaries:
            group.virtual_ips[0] = ip
        else:
            self._primaries.add(where)
            group.virtual_ips.insert(0, ip)


#: ``track <object> interface <name> line-protocol`` in column 0, the
#: line Arista's AVD writes for an object (``trackers.j2``): an object
#: that is up while the interface's line protocol is up.  A VRRP group
#: names the object (``vrrp <id> tracked-object <object> decrement
#: <n>`` or ``shutdown``, AVD's ``vlan-interfaces.j2``); the tree holds
#: the interface (:func:`_tracked_objects_resolved`).
_TRACK_LINE_PROTOCOL_RE = re.compile(
    r"^track[^\S\n]+(?P<object>\S+)[^\S\n]+interface[^\S\n]+(?P<name>\S+)"
    r"[^\S\n]+line-protocol[^\S\n]*$",
    re.MULTILINE,
)

#: A ``tracked-object`` line whose tracking the tree holds: one with a
#: ``decrement``, or with no action (:func:`_object_lines_a_group_tracks`).
_TRACKED_OBJECT_LINE_RE = re.compile(
    r"^[^\S\n]+vrrp[^\S\n]+[0-9]+[^\S\n]+tracked-object[^\S\n]+(?P<object>\S+)"
    r"(?:[^\S\n]+decrement[^\S\n]+[0-9]+)?[^\S\n]*$",
    re.MULTILINE,
)

#: A line under the one before it, at the end of that one.
_INDENTED_LINE_RE = re.compile(r"\r?\n[^\S\r\n]+[^\s!]")

#: A group id a ``vrrp`` line is read for: the digits of one
#: :class:`CanonicalVRRPGroup` can hold (0-4095).  Another is a
#: statement of another kind, said in a row.
_GROUP_ID_RE = re.compile(r"[0-9]{1,3}|[0-3][0-9]{3}|40[0-8][0-9]|409[0-5]")

#: A decrement: a number of at most three digits (a priority is at
#: most 255).
_DECREMENT_RE = re.compile(r"[0-9]{1,3}")

#: The rows of :class:`_VrrpSaid`, by kind: what a row's statement is
#: and what the groups it names lose.  The tree holds a decrement of 1
#: through 255 (``track_decrements``), and has no form for a group that
#: gives up when what it tracks goes down.
_VRRP_WHY: dict[str, tuple[str, str]] = {
    "decrement": (
        "track ... decrement",
        "track by a decrement that is not 1 through 255: what is tracked "
        "is translated, the decrement is not",
    ),
    "shutdown": (
        "tracked-object ... shutdown",
        "give the group up when the object goes down, which the tree has "
        "no form for: the tracking is not translated",
    ),
    "object": (
        "tracked-object",
        "name an object that tracks no interface's line protocol, or one "
        "the config does not define: the tracking is not translated",
    ),
    "key": (
        "authentication",
        "state a key in a form this parser does not read (one the switch "
        "has coded is no key on another device): the group is translated "
        "without it",
    ),
    "other": (
        "of another kind",
        "state a vrrp statement this parser does not read: it is not "
        "translated",
    ),
}


def _tracked_objects_resolved(
    raw: str, said: _VrrpSaid, once: Uniques,
) -> list[str]:
    """Give each VRRP group the interfaces it tracks, from the objects
    its ``tracked-object`` lines name; return the rows of
    ``dropped_tier3_sections`` for what the ``vrrp`` lines leave out.

    An object that tracks an interface's line protocol
    (:data:`_TRACK_LINE_PROTOCOL_RE`) stands for that interface, which
    is what ``track_interfaces`` holds and what the VRRP of the other
    platforms tracks.  Any other object, or a name the config defines
    no object for, is no interface: the group is left without it, and
    a row names the group.  Where the config defines an object twice,
    the later line is the object.  The ``track`` line of an object a
    group tracks is no statement left out
    (:func:`_object_lines_a_group_tracks`): the object is not written as
    an object.  A decrement of 1 through 255 is held for the interface
    (``track_decrements``); another is said in a row.  Up to 0.8.2 no
    ``tracked-object`` line was read, nor a decrement, and nothing said
    so.

    Args:
        raw: The configuration text.
        said: What the ``vrrp`` lines left, from the stanza reader.
        once: The parse's :class:`.._helpers.Uniques`.

    Returns:
        The rows (:func:`_vrrp_rows`).
    """
    objects: dict[str, str] = {}
    for m in ticked(_TRACK_LINE_PROTOCOL_RE.finditer(raw)):
        objects[m.group("object")] = m.group("name")
    for group, where, name, decrement in ticked(said.objects):
        tracked = objects.get(name)
        if tracked is None:
            said.say("object", where)
            continue
        once.add(group.track_interfaces, tracked)
        if decrement is not None:
            _hold_a_decrement(group, tracked, decrement, said, where)
    return _vrrp_rows(said.rows)


def _hold_a_decrement(
    group: CanonicalVRRPGroup,
    tracked: str,
    decrement: int,
    said: _VrrpSaid,
    where: str,
) -> None:
    """Hold *decrement* for the interface *tracked* of *group*, or,
    outside 1 through 255, say the group *where* in a row."""
    if 1 <= decrement <= 255:
        group.track_decrements[tracked] = decrement
    else:
        said.say("decrement", where)


def _vrrp_rows(rows: dict[str, dict[str, None]]) -> list[str]:
    """One row of ``dropped_tier3_sections`` for each kind of ``vrrp``
    statement that is not translated (:data:`_VRRP_WHY`): the first
    few groups and how many there are, never a value."""
    out = []
    for kind, (label, why) in _VRRP_WHY.items():
        listed = list(rows.get(kind, {}))
        if not listed:
            continue
        shown = ", ".join(listed[:_NAMED_IN_A_ROW])
        if len(listed) > _NAMED_IN_A_ROW:
            shown += ", ..."
        out.append(
            f"interface vrrp {label}: {len(listed)} group(s) ({shown}) {why}"
        )
    return out


def _bind_one_gateway(
    iface: CanonicalInterface,
    family: str,
    rest: list[str],
    free: dict[str, tuple[list[int], dict[tuple[int, str], list[Any]]]],
) -> bool:
    """Bind one gateway value to a free address of *iface*; say whether.

    *free* indexes the interface's own addresses that have no gateway
    yet by (length, network), the first address of a network last,
    with the lengths there are, made once a family: a line costs one
    look-up a length (at most 129), however many lines the stanza
    has.  The gateway goes on the first free address of its network;
    a gateway equal to that address is not bound (EOS gives an
    interface no virtual address that is its own).
    """
    if len(rest) != 1:
        return False
    value, _, length = rest[0].partition("/")
    version = 4 if family == "ip" else 6
    try:
        gateway = ipaddress.ip_address(value)
        wanted = int(length) if length else None
    except ValueError:
        return False
    if gateway.version != version:
        return False
    if family not in free:
        index: dict[tuple[int, str], list[Any]] = {}
        held = iface.ipv4_addresses if version == 4 else iface.ipv6_addresses
        for addr in held:
            if not addr.ip or addr.virtual_gateway_address:
                continue
            if getattr(addr, "scope", "global") == "link-local":
                continue
            try:
                net = ipaddress.ip_network(f"{addr.ip}/{addr.prefix_length}", strict=False)
            except ValueError:
                continue
            index.setdefault((addr.prefix_length, str(net)), []).append(addr)
        for bucket in index.values():
            bucket.reverse()
        free[family] = (sorted({n for n, _ in index}, reverse=True), index)
    lengths, index = free[family]
    for n in lengths if wanted is None else [wanted]:
        if not 0 <= n <= gateway.max_prefixlen:
            return False
        bucket = index.get((n, str(ipaddress.ip_network(f"{gateway}/{n}", strict=False))))
        if not bucket:
            continue
        if bucket[-1].ip == str(gateway):
            return False
        bucket.pop().virtual_gateway_address = str(gateway)
        return True
    return False


def _apply_iface_subcommand(  # noqa: C901
    iface: CanonicalInterface,
    line: str,
    lag_members: dict[int, list[str]],
    lag_modes: dict[int, str],
    intent: CanonicalIntent,
    vxlan_state: dict[str, Any] | None = None,
    once: Uniques | None = None,
    trunks: TrunksByName | None = None,
    varp: dict[str, list[tuple[str, list[str]]]] | None = None,
    unread_ends: dict[str, dict[str, None]] | None = None,
    vrrp_said: _VrrpSaid | None = None,
    modes: ModesNotHeld | None = None,
) -> None:
    """Apply one indented sub-command to *iface*.

    ``once`` appends a value to a list of one record unless the list
    has it (:class:`.._helpers.Uniques`); the stanza reader hands in
    the one it made for the parse.  A caller that has none may leave
    it out.

    ``trunks`` is told what the interface states about its trunk --
    each ``switchport trunk allowed vlan`` line, and ``switchport mode
    trunk`` -- so that the stanza reader can tell a trunk that states
    no list (every VLAN on EOS) from one that states an empty one
    (:class:`.._helpers.TrunksByName`).  Only a mode line makes a
    port a trunk: a trunk line on a port that states no mode is kept
    and not acted on, as EOS does.  A caller that has none may
    leave it out; the interface's list is then taken as stated.

    ``varp`` is given each ``ip virtual-router address`` and ``ipv6
    virtual-router address`` line, by interface, for
    :func:`_bind_virtual_router_addresses`.  A caller that has none
    may leave it out; such a line is then not read.

    ``unread_ends`` is given, by statement, each interface with a
    ``tunnel source``, ``tunnel destination`` or ``tunnel mode`` line
    of a form that is not read (:func:`_read_tunnel_end`,
    :data:`_TUNNEL_MODES`), for the rows
    (:func:`_unread_end_rows`).  A caller that has none may leave it
    out.

    ``vrrp_said`` is given each ``tracked-object`` line, and each
    ``vrrp`` statement the tree does not hold (a decrement, a
    ``shutdown`` action, a statement of another kind), for
    :func:`_tracked_objects_resolved`.  A caller that has none may leave
    it out; such a line is then not read.

    ``modes`` is given each ``switchport mode`` line, for the row the
    caller makes of a mode the tree does not hold
    (:class:`.._helpers.ModesNotHeld`).  A caller that has none may
    leave it out; such a line is not read either way.
    """
    words = line.split()
    if (
        len(words) >= 3
        and words[0].lower() in ("ip", "ipv6")
        and words[1].lower() == "virtual-router"
        and words[2].lower() == "address"
    ):
        if varp is not None:
            varp.setdefault(iface.name, []).append((words[0].lower(), words[3:]))
        return
    if line == "shutdown":
        iface.enabled = False
        return
    if line == "no shutdown":
        iface.enabled = True
        return
    if line.startswith("description "):
        desc = line.split(None, 1)[1].strip()
        # EOS often quotes descriptions; strip bracketing quotes.
        if len(desc) >= 2 and desc[0] == desc[-1] and desc[0] in "\"'":
            desc = desc[1:-1]
        iface.description = desc
        return
    if line.startswith("ip address virtual "):
        # VARP virtual IP (Wave C anycast-gateway wire-up).  Three
        # shapes:
        #   ``ip address virtual X/Y``                — primary VARP
        #   ``ip address virtual X/Y secondary``      — secondary VARP
        #   ``ip address virtual source-nat vrf V address Z``  — Tier 3
        #
        # The source-nat sibling is a DISTINCT feature (VARP source-NAT
        # for VRF-leaked traffic; not anycast-gateway).  Discriminate
        # on the first token after ``virtual``: if it's ``source-nat``,
        # parse-and-ignore.  See
        # ``docs/v0.2.0-planning/02-anycast-gateway/02-per-vendor-grammar.md``
        # § "Arista EOS edge case 5".
        rest = line.split(None, 3)[3].strip()
        tokens = rest.split()
        if not tokens:
            return
        if tokens[0] == "source-nat":
            # Tier-3 — parse-and-ignore.
            return
        addr_token = tokens[0]
        is_secondary = len(tokens) >= 2 and tokens[1].lower() == "secondary"
        if "/" in addr_token:
            ip_str, prefix_str = addr_token.split("/", 1)
            try:
                prefix_int = int(prefix_str)
            except ValueError:
                return
            # One address is both: Arista's manual ("VXLAN
            # Configuration", ``ip address virtual``) gives it to the
            # VLAN interface as its primary IPv4 address and as its
            # virtual one.  So it is held as an NX-OS anycast gateway
            # is, ``ip == virtual_gateway_address``.  Up to 0.8.2 the
            # record had no address of its own, and a target with no
            # form for the gateway wrote ``ip address /24``.
            iface.ipv4_addresses.append(CanonicalIPv4Address(
                ip=ip_str,
                prefix_length=prefix_int,
                is_secondary=is_secondary,
                virtual_gateway_address=ip_str,
            ))
        return
    if line.startswith("ip address "):
        # ``ip address 10.0.0.1/31`` — CIDR form only (EOS).
        # ``ip address 10.0.0.1/31 secondary`` — secondary address.
        rest = line.split(None, 2)[2].strip()
        tokens = rest.split()
        addr = tokens[0]
        if addr.lower() == "dhcp":
            # ``ip address dhcp``: the interface takes its address
            # from a DHCP server (Arista's AVD writes it as the
            # interface's ``ip address`` line).  Up to 0.8.2 it was
            # not read, and the interface came out with no address in
            # a job that said nothing.
            iface.dhcp_client = True
            return
        # Mirror the VARP branch: a ``secondary`` keyword after the
        # address marks an additional (non-primary) address.  Captured
        # into ``is_secondary`` (R-13) so the fact survives the round-
        # trip and cross-vendor hops, instead of being silently dropped.
        is_secondary = len(tokens) >= 2 and tokens[1].lower() == "secondary"
        if "/" in addr:
            ip, prefix = addr.split("/", 1)
            try:
                iface.ipv4_addresses.append(CanonicalIPv4Address(
                    ip=ip,
                    prefix_length=int(prefix),
                    is_secondary=is_secondary,
                ))
            except ValueError:
                pass
        return
    if line.startswith("ipv6 address virtual "):
        # IPv6 VARP (EOS 4.30+).  Mirror of the v4 path: the address
        # is the interface's own and the gateway.
        rest = line.split(None, 3)[3].strip()
        tokens = rest.split()
        if not tokens:
            return
        addr_token = tokens[0]
        is_secondary = len(tokens) >= 2 and tokens[1].lower() == "secondary"
        if "/" in addr_token:
            ip_str, prefix_str = addr_token.split("/", 1)
            try:
                prefix_int = int(prefix_str)
            except ValueError:
                return
            iface.ipv6_addresses.append(CanonicalIPv6Address(
                ip=ip_str,
                prefix_length=prefix_int,
                scope="global",
                is_secondary=is_secondary,
                virtual_gateway_address=ip_str,
            ))
        return
    if line.startswith("ipv6 address "):
        # GAP-EVPN-3: ``ipv6 address 2001:db8::1/64`` (global) or
        # ``ipv6 address fe80::1 link-local`` (explicit link-local).
        # The link-local form is keyword-tagged on EOS and Cisco
        # IOS-XE; we normalise the canonical ``scope`` enum here.
        tail = line.split(None, 2)[2].strip()
        tokens = tail.split()
        if not tokens:
            return
        # IPv6 dynamic-address keywords are detected first; ``ipv6
        # address dhcp`` and ``ipv6 address auto-config`` populate
        # ``dhcp_client_v6`` rather than ``ipv6_addresses``.
        # ``autoconfig`` is IOS-XE's spelling, which this codec wrote up
        # to 0.8.2.
        head = tokens[0].lower()
        if head == "dhcp":
            iface.dhcp_client_v6 = "dhcp6"
            return
        if head in ("auto-config", "autoconfig"):
            iface.dhcp_client_v6 = "slaac"
            return
        addr = tokens[0]
        scope = "global"
        if len(tokens) >= 2 and tokens[1].lower() == "link-local":
            scope = "link-local"
        if "/" in addr:
            ip, prefix = addr.split("/", 1)
            try:
                iface.ipv6_addresses.append(CanonicalIPv6Address(
                    ip=ip,
                    prefix_length=int(prefix),
                    scope=scope,
                ))
            except ValueError:
                pass
        elif scope == "link-local":
            # ``ipv6 address fe80::1 link-local`` (no /N) — EOS
            # accepts a bare link-local address with implicit /64
            # in the fe80::/10 block.  Store the literal /64 as
            # the canonical default.
            try:
                iface.ipv6_addresses.append(CanonicalIPv6Address(
                    ip=addr,
                    prefix_length=64,
                    scope="link-local",
                ))
            except ValueError:
                pass
        return
    if line.startswith("mtu "):
        try:
            iface.mtu = int(line.split()[1])
        except (ValueError, IndexError):
            pass
        return
    # Tunnel-mode discriminator on ``Tunnel<N>`` stanzas, read by its
    # words (:data:`_TUNNEL_MODES`): the one-word forms read before.
    # Any other -- more words (``gre multipoint``), or ``ipv6ip``
    # (IPv6 over IPv4, which is not ``ipip`` and was read as it up to
    # 0.8.2) -- leaves the tunnel with no kind and is said in a row.
    # What EOS takes for a tunnel that states no mode line is not
    # established (no Arista page was read that says), so such a
    # tunnel keeps no kind.
    if line.startswith("tunnel mode "):
        mode = _TUNNEL_MODES.get(" ".join(line.lower().split()[2:]))
        iface.tunnel_type = mode or ""
        if mode is None and unread_ends is not None:
            unread_ends.setdefault("tunnel mode", {})[iface.name] = None
        return
    if line.startswith(("tunnel source ", "tunnel destination ")):
        _read_tunnel_end(iface, line.split()[1:], unread_ends)
        return
    if line.startswith("channel-group "):
        # ``channel-group 1 mode active`` — LAG membership + LACP mode.
        parts = line.split()
        if len(parts) >= 2:
            try:
                chan_id = int(parts[1])
                lag_members.setdefault(chan_id, []).append(iface.name)
                if trunks is not None:
                    trunks.member_line(iface.name, f"Port-Channel{chan_id}")
                # Capture the LACP mode token (parts[3] after ``mode``) so a
                # passive / static (``on``) bundle round-trips instead of
                # silently defaulting to "active" (audit bb47f21 T0-1).
                if len(parts) >= 4 and parts[2].lower() == "mode":
                    lag_modes[chan_id] = _LAG_MODE_MAP.get(
                        parts[3].lower(), "active"
                    )
            except ValueError:
                pass
        return
    # GAP 7: routed sub-interface 802.1Q tag.  EOS writes
    # ``encapsulation dot1q vlan N`` (the ``vlan`` keyword is required —
    # verified vs an independent Batfish parse), and ``encapsulation
    # dot1q vlan N inner M`` for a sub-interface of two tags; a bare
    # ``encapsulation dot1q N`` is tolerated.  Stored on the dedicated
    # dot1q_vlan / dot1q_inner_vlan fields, NOT access_vlan (a routed
    # sub-iface is L3).  Read whole (:func:`_tags_of`): ``split()[-1]``
    # took the INNER tag of ``vlan 10 inner 20`` for the outer one.
    if _is_tag_statement(line):
        tags = _tags_of(line)
        if tags is not None:
            iface.dot1q_vlan, iface.dot1q_inner_vlan = tags
        return
    # ``switchport mode access`` / ``switchport access vlan N`` /
    # ``switchport trunk allowed vlan L`` — parse-and-record.
    if line.startswith("switchport access vlan "):
        try:
            iface.access_vlan = int(line.split()[-1])
            # A port that states no mode is in EOS's default mode,
            # access.  A mode a mode line stated is that line's: EOS
            # keeps an access VLAN on a trunk without acting on it.
            iface.switchport_mode = iface.switchport_mode or "access"
        except ValueError:
            pass
        return
    if line.startswith("switchport trunk allowed vlan "):
        # ``switchport trunk allowed vlan 10,20,30-35``.  The line says
        # what the port carries WHEN it is a trunk, not that it is one:
        # EOS keeps it on an access port without acting on it, and
        # prints it ahead of ``switchport mode trunk``.  Read as a
        # trunk (up to 0.8.2), an access port in VLAN 10 that kept a
        # trunk line was a trunk on every target, and its VLAN was
        # gone.  The mode is the mode line's, and the access VLAN stays.
        tail = line.split(None, 4)[-1]
        if trunks is None:
            iface.trunk_allowed_vlans = merge_trunk_allowed(
                iface.trunk_allowed_vlans, tail, parse_ids=_expand_vlan_list,
            )
        else:
            iface.trunk_allowed_vlans = trunks.allowed_line(iface.name, tail)
        return
    if line.startswith("switchport trunk native vlan "):
        # Phase 4b Wave 7c-C: ``switchport trunk native vlan <N>``.
        # Symmetric with the Cisco IOS-XE / Arista render emit;
        # without parse symmetry, a Cisco→Arista round-trip flips
        # native-tagged ports from untagged_ports back into
        # tagged_ports under :func:`project_switchport_to_vlan`.
        # Arista EOS accepts the same syntax as Cisco IOS-XE here
        # (Arista EOS User Manual, "Switchport Configuration").
        # The id and ``tag`` are one argument of one command on EOS
        # (``switchport trunk native vlan VLAN_ID``, whose options
        # are a VLAN number or ``tag``): the line met last stands.
        # Like the allowed line, it makes no port a trunk.
        try:
            iface.trunk_native_vlan = int(line.split()[-1])
            if trunks is not None:
                trunks.native_is_tagged(iface.name, tagged=False)
        except ValueError:
            # ``switchport trunk native vlan tag`` is no id: the
            # native VLAN is sent tagged, and the trunk carries no
            # VLAN untagged -- no native VLAN, and none filled in.
            if trunks is not None and tags_its_native_vlan(line):
                iface.trunk_native_vlan = None
                trunks.native_is_tagged(iface.name)
        return
    if line == "switchport mode trunk":
        iface.switchport_mode = "trunk"
        if modes is not None:
            modes.held(iface.name)
        if trunks is not None:
            trunks.says_trunk(iface.name)
        # An access VLAN an earlier ``switchport access vlan`` line set
        # stays: EOS keeps the line and does not act on it while the
        # port is a trunk, and prints it ahead of the mode line.  The
        # renderer writes it back (``kept_access_line``).  Up to 0.8.2
        # it was cleared here, and lost.
        return
    if line == "switchport mode access":
        iface.switchport_mode = "access"
        if modes is not None:
            modes.held(iface.name)
        if trunks is not None:
            # The mode stated last: a member of this port-channel
            # carries none of a trunk's VLANs.
            trunks.mode_line(iface.name, "access")
        return
    if line.startswith("switchport mode "):
        stated = line[len("switchport mode "):]
        held = a_mode_read("arista_eos", stated)
        if held is not None:
            # A Q-in-Q port (``dot1q-tunnel``): its access VLAN, a line
            # before this one or after it, is its outer VLAN.
            iface.switchport_mode = held
            if modes is not None:
                modes.held(iface.name)
            if trunks is not None:
                trunks.mode_line(iface.name, held)
            return
        # A mode the tree does not hold (``tap``, ``tool``): not read,
        # as up to 0.8.2, and now said in a row.
        if modes is not None:
            modes.not_held(iface.name, stated)
        return
    if trunks is not None and trunks.layer_line(iface.name, line):
        # ``no switchport``: a routed port, noted on its record once the
        # config has been read.  ``switchport`` takes it back.
        return
    # GAP 6: ``vrf <name>`` on an Ethernet / Port-Channel / Loopback /
    # Vlan interface sets per-interface VRF membership.
    # NOT ``vrf definition`` (that's a top-level stanza already
    # caught by _VRF_INSTANCE_RE); we just match bare ``vrf X``.
    if line.startswith("vrf ") and not line.startswith((
        "vrf instance", "vrf definition",
    )):
        parts = line.split()
        # EOS interface VRF assignment has two syntaxes: modern ``vrf <name>``
        # and legacy ``vrf forwarding <name>``.  Strip the optional
        # ``forwarding`` keyword so the canonical VRF name is ``<name>`` (not
        # ``forwarding <name>``) — otherwise every target renders a bogus
        # space-bearing VRF name.  A bare ``vrf forwarding`` (no trailing
        # token) is the modern form of a VRF literally named ``forwarding``.
        if len(parts) >= 3 and parts[1] == "forwarding":
            iface.vrf = parts[2]
        elif len(parts) >= 2:
            iface.vrf = parts[1]
        return
    # --- Classic VRRP (Wave B) -------------------------------------
    # Arista EOS multi-line VRRP grammar, both modern (``ipv4`` /
    # ``ipv6`` family discriminator) and legacy (bare ``ip``) forms.
    # Every ``vrrp <gid> ...`` sub-command on the same interface
    # converges onto a single :class:`CanonicalVRRPGroup` keyed by
    # gid via :func:`_vrrp_group_for`.  See
    # ``docs/v0.2.0-planning/01-vrrp-canonical/03-parse-render-
    # touchpoints.md`` § "2. arista_eos" for the field-by-field
    # mapping.
    if line.startswith(("vrrp ", "no vrrp ")):
        if vrrp_said is None:
            vrrp_said = _VrrpSaid()
        # A line with no group a record can hold (the digits of one,
        # 0-4095) is a statement of another kind.
        gid = words[2] if words[0] == "no" and len(words) > 2 else words[1]
        if not _GROUP_ID_RE.fullmatch(gid):
            vrrp_said.say("other", f"{iface.name} vrrp")
            return
        # The group's number, not the word: ``010`` and ``10`` are one.
        where = f"{iface.name} vrrp {int(gid)}"
        # ``vrrp <gid> ipv4 version 2|3``, and ``no vrrp <gid> ipv4
        # version``, which goes back to the default: version 2, given
        # once the whole config is read (:func:`_vrrp_versions_settled`).
        if words[0] == "vrrp" and words[2:4] == ["ipv4", "version"] and words[4:] in (["2"], ["3"]):
            _vrrp_group_for(iface, int(gid), mode="vrrp").vrrp_version = int(words[4])
            return
        if words[0] == "no" and words[3:5] == ["ipv4", "version"] and words[5:] in ([], ["2"], ["3"]):
            _vrrp_group_for(iface, int(gid), mode="vrrp").vrrp_version = None
            return
        # ``vrrp <gid> ipv4 <ip> [secondary]`` (modern) or ``vrrp <gid>
        # ip <ip>`` (legacy).
        m = re.match(
            r"^vrrp\s+(\d+)\s+(?:ipv4|ip)\s+(\S+)(\s+secondary)?\s*$", line,
        )
        if m:
            g = _vrrp_group_for(iface, int(m.group(1)), mode="vrrp")
            vrrp_said.address(
                g, where, m.group(2), secondary=m.group(3) is not None,
            )
            return
        # ``vrrp <gid> ipv6 <ip>``
        m = re.match(r"^vrrp\s+(\d+)\s+ipv6\s+(\S+)\s*$", line)
        if m:
            g = _vrrp_group_for(iface, int(m.group(1)), mode="vrrp")
            g.virtual_ipv6s.append(m.group(2))
            return
        # ``vrrp <gid> priority <N>``  /  ``vrrp <gid> priority-level <N>``
        m = re.match(
            r"^vrrp\s+(\d+)\s+priority(?:-level)?\s+(\d+)\s*$", line,
        )
        if m:
            try:
                pri = int(m.group(2))
            except ValueError:
                return
            # Schema clamps to 1..254; defensively skip out-of-range
            # values rather than raising at parse-time.
            if 1 <= pri <= 254:
                g = _vrrp_group_for(iface, int(m.group(1)), mode="vrrp")
                g.priority = pri
            return
        # ``vrrp <gid> preempt`` / ``no vrrp <gid> preempt``
        m = re.match(
            r"^(no\s+)?vrrp\s+(\d+)\s+preempt\b.*$", line,
        )
        if m:
            g = _vrrp_group_for(iface, int(m.group(2)), mode="vrrp")
            g.preempt = not bool(m.group(1))
            return
        # ``vrrp <gid> session description <text>`` (operator-supplied),
        # or the older ``vrrp <gid> description <text>``; pattern is
        # ``_VRRP_DESCRIPTION_RE`` (module-level, ReDoS-hardened + guard-pinned).
        m = _VRRP_DESCRIPTION_RE.match(line)
        if m:
            g = _vrrp_group_for(iface, int(m.group(1)), mode="vrrp")
            text = m.group(2).strip()
            # Bracketing quotes (EOS sometimes quotes descriptions) —
            # strip them so the canonical value matches the operator
            # intent rather than the wire spelling.
            if len(text) >= 2 and text[0] == text[-1] and text[0] in '"\'':
                text = text[1:-1]
            g.description = text
            return
        # ``vrrp <gid> track <iface> [decrement <N>]``: the tree
        # carries the interface, and its decrement
        # (:func:`_hold_a_decrement`).
        m = re.match(
            r"^vrrp\s+(\d+)\s+track\s+(\S+)"
            r"(?:\s+decrement\s+(\d+))?\s*$",
            line,
        )
        if m:
            g = _vrrp_group_for(iface, int(m.group(1)), mode="vrrp")
            tracked = m.group(2)
            (once if once is not None else Uniques()).add(g.track_interfaces, tracked)
            dec = m.group(3)
            if dec is not None:
                # Too long to be a priority, or not ASCII: said.
                value = int(dec) if dec.isascii() and len(dec) <= 3 else 0
                _hold_a_decrement(g, tracked, value, vrrp_said, where)
            return
        # ``vrrp <gid> tracked-object <object> [decrement <N> |
        # shutdown]``, the form Arista's AVD writes: the object is
        # resolved to the interface it tracks once the whole config is
        # read (:func:`_tracked_objects_resolved`), with its decrement;
        # a group that gives up when the object goes down tracks
        # nothing in the tree, and a row says so.
        if (
            len(words) >= 4
            and words[0] == "vrrp"
            and words[2] == "tracked-object"
        ):
            g = _vrrp_group_for(iface, int(words[1]), mode="vrrp")
            action = words[4:]
            if action == ["shutdown"]:
                vrrp_said.say("shutdown", where)
            elif not action or (
                len(action) == 2
                and action[0] == "decrement"
                and _DECREMENT_RE.fullmatch(action[1])
            ):
                vrrp_said.objects.append(
                    (g, where, words[3], int(action[1]) if action else None),
                )
            else:
                vrrp_said.say("other", where)
            return
        # ``vrrp <gid> advertisement interval <N>``, in seconds, or the
        # older ``vrrp <gid> timers advertise <N>``.
        m = re.match(
            r"^vrrp\s+(\d+)\s+(?:advertisement\s+interval|timers\s+advertise)"
            r"\s+(\d+)\s*$",
            line,
        )
        if m:
            g = _vrrp_group_for(iface, int(m.group(1)), mode="vrrp")
            try:
                g.advertisement_interval = int(m.group(2))
            except ValueError:
                pass
            return
        # ``vrrp <gid> mac-address <MAC>`` — per-group MAC override.
        m = re.match(
            r"^vrrp\s+(\d+)\s+mac-address\s+(\S+)\s*$", line,
        )
        if m:
            g = _vrrp_group_for(iface, int(m.group(1)), mode="vrrp")
            g.virtual_mac = m.group(2).strip().lower()
            return
        # ``vrrp <gid> peer authentication text <key>`` /
        # ``vrrp <gid> peer authentication ietf-md5 key-string [0]
        # <key>``, and the older ``vrrp <gid> authentication text|md5``.
        # A key after a ``7`` is coded: it matches neither pattern, and
        # its row is the one of a key that is not read.
        m = re.match(
            r"^vrrp\s+(\d+)\s+(?:peer\s+)?authentication\s+text\s+(\S+)\s*$",
            line,
        )
        if m:
            g = _vrrp_group_for(iface, int(m.group(1)), mode="vrrp")
            g.authentication = f"plain:{m.group(2)}"
            return
        m = re.match(
            r"^vrrp\s+(\d+)\s+(?:peer\s+)?authentication\s+(?:ietf-)?md5"
            r"\s+key-string\s+(?:0\s+)?(\S+)\s*$",
            line,
        )
        if m:
            g = _vrrp_group_for(iface, int(m.group(1)), mode="vrrp")
            g.authentication = f"md5:{m.group(2)}"
            return
        # Any other ``vrrp <gid> ...`` sub-command (``shutdown``, a
        # version other than 2 or 3, a delay, a key the switch has
        # coded) is not translated, and a row names its group.  Up to
        # 0.8.2 such a
        # line was eaten here, and nothing said so: a group that was
        # shut down came out as a group that runs.
        states_a_key = words[0] == "vrrp" and "authentication" in words[2:4]
        vrrp_said.say("key" if states_a_key else "other", where)
        return
    # GAP 6: Vxlan interface sub-commands — VLAN↔VNI mappings and
    # VRF↔L3-VNI mappings live here.  ``iface.name`` starts with
    # ``Vxlan`` (``Vxlan1`` / ``Vxlan2``).
    if iface.name.lower().startswith("vxlan"):
        # GAP-EVPN-2: ``vxlan source-interface <NAME>`` is a
        # switch-level setting that applies to every VNI emitted
        # from this stanza.  Capture into vxlan_state; the parse-
        # walk's post-pass stamps the value onto each record.
        m = re.match(r"^vxlan\s+source-interface\s+(\S+)\s*$", line)
        if m and vxlan_state is not None:
            vxlan_state["source_interface"] = m.group(1)
            # Back-patch any VNI records that were already emitted
            # before the source-interface line (rare; supports
            # operator orderings that put mappings before globals).
            # Those are exactly the records in ``unsourced``: every
            # record made after this line is made with a source.
            for rec in vxlan_state["unsourced"]:
                if not rec.source_interface:
                    rec.source_interface = m.group(1)
            vxlan_state["unsourced"] = []
            return
        # GAP-EVPN-2: ``vxlan udp-port <N>`` — switch-level.
        m = re.match(r"^vxlan\s+udp-port\s+(\d+)\s*$", line)
        if m and vxlan_state is not None:
            try:
                port = int(m.group(1))
            except ValueError:
                return
            vxlan_state["udp_port"] = port
            # The records still on the default port are the only ones
            # this line can change, and it changes nothing when the
            # port it states IS the default.
            if port != 4789:
                for rec in vxlan_state["at_default_port"]:
                    if rec.udp_port == 4789:
                        rec.udp_port = port
                vxlan_state["at_default_port"] = []
            return
        # ``vxlan vlan <vid> vni <vni>``
        m = re.match(r"^vxlan\s+vlan\s+(\d+)\s+vni\s+(\d+)\s*$", line)
        if m:
            try:
                vid = int(m.group(1))
                vni = int(m.group(2))
            except ValueError:
                return
            rec = CanonicalVxlan(
                vlan_id=vid,
                vni=vni,
                source_interface=(
                    vxlan_state["source_interface"]
                    if vxlan_state else ""
                ),
                udp_port=(
                    vxlan_state["udp_port"]
                    if vxlan_state else 4789
                ),
            )
            intent.vxlan_vnis.append(rec)
            if vxlan_state is not None:
                vxlan_state["records"].append(rec)
                if not rec.source_interface:
                    vxlan_state["unsourced"].append(rec)
                if rec.udp_port == 4789:
                    vxlan_state["at_default_port"].append(rec)
            return
        # ``vxlan vrf <name> vni <vni>`` — L3 VNI for Type-5.
        m = re.match(r"^vxlan\s+vrf\s+(\S+)\s+vni\s+(\d+)\s*$", line)
        if m:
            vrf_name = m.group(1)
            try:
                l3_vni = int(m.group(2))
            except ValueError:
                return
            instances = (
                vxlan_state["instances"] if vxlan_state is not None
                else GrowingIndex(lambda: intent.routing_instances, lambda ri: ri.name)
            )
            ri = instances.get(vrf_name)
            if ri is None:
                ri = CanonicalRoutingInstance(
                    name=vrf_name, l3_vni=l3_vni,
                )
                intent.routing_instances.append(ri)
            else:
                ri.l3_vni = l3_vni
            return
        # Other ``vxlan virtual-router`` / ``vxlan flood vtep`` lines
        # fall through to parse-and-ignore — vendor-native details
        # we don't model cross-vendor today.
    # Unrecognised sub-command — parse-and-ignore.


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _infer_iface_type(name: str) -> str:
    """Infer IANA iftype from an EOS interface name."""
    lower = name.lower()
    if lower.startswith("ethernet"):
        return "ianaift:ethernetCsmacd"
    if lower.startswith("management"):
        return "ianaift:ethernetCsmacd"
    if lower.startswith("loopback"):
        return "ianaift:softwareLoopback"
    if lower.startswith("vlan"):
        return "ianaift:l3ipvlan"
    if lower.startswith("port-channel"):
        return "ianaift:ieee8023adLag"
    if lower.startswith("tunnel"):
        return "ianaift:tunnel"
    return ""


def _expand_vlan_list(spec: str) -> list[int]:
    """Expand a VLAN-list spec like ``10,20,30-35`` into [10,20,30..35].

    Arista's near-twin of the shared ``_helpers._parse_vlan_list``: it is
    deliberately NOT converged because it accepts ``int(chunk)`` forms
    (``"+10"``) that the canonical ``str.isdigit()`` gate rejects (see
    ``tests/.../test_helpers_equivalence.py``).  It is injected into
    :func:`.._helpers.merge_trunk_allowed` as that function's ``parse_ids``
    so the trunk add/remove keyword logic is shared without changing
    arista's id-list behaviour.
    """
    out: list[int] = []
    for chunk in spec.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "-" in chunk:
            a, b = chunk.split("-", 1)
            try:
                a_i, b_i = int(a), int(b)
            except ValueError:
                continue
            # Clamp to the valid VLAN space before materializing so a huge
            # span cannot OOM the process (valid sub-range preserved).
            a_i, b_i = max(1, a_i), min(4094, b_i)
            if a_i <= b_i:
                charge("vlan_ids", b_i - a_i + 1, chunk)
                out.extend(VLAN_IDS[a_i:b_i + 1])
        else:
            try:
                out.append(int(chunk))
            except ValueError:
                continue
    return out
