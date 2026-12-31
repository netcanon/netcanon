"""
Aruba AOS-S parser — ``show running-config`` text to ``CanonicalIntent``.

Extracted from ``codec.py`` during the parse/render split per the
``codecs/README.md`` split-codec convention.  Public functions
(consumed by ``codec.py`` and ``deployment_detect.py``):

* :func:`parse_intent` — one-shot parse entry: raw text in, fully-
  populated :class:`CanonicalIntent` out.
* :func:`without_banner_bodies` — the text with every line of each
  banner emptied, which every reader of the parse is given (the
  codec's Tier-3 rows and the deployment detector among them; the
  probe reads the text as it came).

The parser walks the input line by line, from column 0, and hands the
body of a ``vlan``, ``interface`` or ``vrrp vrid`` stanza to its own
reader (``_parse_vlan_stanza`` / ``_parse_interface_stanza`` /
``_parse_vrrp_group_stanza``).  A stanza ends where the switch ends a
context: at its ``exit`` or an ``end`` (:func:`_leaves`), or at a line
in column 0 that enters another context or that the top of the config
reads (``ip route ...``, ``trunk ...``) -- :func:`_ends_the_stanza`.
Indentation alone ends nothing: HPE describes a context by the
commands that enter and leave it, and a config pasted with its
indentation lost (``name "VLAN2"`` and ``untagged A1`` at column 0
under ``vlan 2``) is read as the one it was.  An ``oobm`` stanza is
the management port's, and nothing in it is read
(:func:`_past_the_oobm_stanza`).

A port's VLANs can be stated from the port's side as well:
``interface 4`` / ``untagged vlan 20``, or ``interface 4 untagged vlan
20`` on one line.  Such a line is the VLAN's own line of the same
meaning, read where it stands, and the later of two lines wins
(:class:`_Memberships`).  A stanza for several ports (``interface
1,3``, ``interface 1-4``) gives its VLAN lines to each port, makes no
record named after the list, and says what else it sets.

A switch has one manager and one operator account, set by ``password
manager`` / ``password operator``: of several lines of a role the last
is the switch's, and the earlier are said.  A line printed without
``include-credentials`` names no user and no value, and is an account
of the role's default name that holds no secret.  With
``encrypt-credentials`` on, the switch prints the two accounts as
``encrypted-password`` lines, read as the same accounts with the
switch's ciphertext behind a tag only AOS-S takes.  The local users
beside them (``aaa authentication local-user``) are read too, at the
privilege level of a ``Level-N`` group and at 1 in any other.  The
two accounts come first in the tree, the local users after them.

Wire-format surfaces handled (mirrors the codec's CapabilityMatrix
``supported`` list): hostname, the domain, DNS, NTP (the time
servers the switch polls) and syslog, read by
:mod:`.management_plane`, SNMP (community /
location / contact / trap-host / v3 USM users with separate
``snmpv3 user`` and ``snmpv3 group`` lines, of a switch that runs
SNMPv3: ``snmpv3 enable``; a host sent SNMPv3 notifications, from its
``snmpv3 notify``, ``targetaddress`` and ``params`` lines), local users, RADIUS
servers, VLANs (with absorbed SVI L3), physical interfaces
(IPv4 + IPv6 with global / link-local scope discriminator; a port
that only a VLAN's list or a ``trunk`` line names has a record like
one with a stanza), LAG
trunk membership, static routes / default-gateway, and **VRRP
groups** (``vrrp vrid N`` sub-block inside ``vlan N`` stanza
with owner / backup / virtual-ip-address / priority / preempt-mode /
advertise-interval / enable).  VRRP groups attach to
the synthesised ``VlanN`` :class:`CanonicalInterface` via the
existing SVI-absorption path; an SVI is defensively synthesised
when a VLAN has VRRP but no IP.

The switch's own DHCP server is read too (:class:`_DhcpServer`): a
``dhcp-server pool`` that the server would run becomes a DHCP pool of
the tree, on the ``Vlan<N>`` whose subnet it is where that VLAN states
``dhcp-server``, and on no interface where it is not (a pool HPE's
examples serve to clients a relay forwards).  A pool the server would
not run -- the server is not enabled, or the pool is neither a network
with a range nor a static binding -- is left out and said, and what a
pool states that the tree has no place for is said.

Each line in column 0 that the walk reads nothing of -- no branch of
it takes the line, or it is an ``snmp-server community`` line after
the first -- and that no Tier-3 pattern gives a row of its own is a
row of ``dropped_tier3_sections``: its command word, never a value
(:func:`_rows_for_what_no_reader_takes`).

Internal helpers re-exported from ``codec.py`` for tests that pin the
parser's structural contract (``_parse_port_list``,
``_format_port_list`` is in :mod:`.render`):

* :func:`_parse_port_list` — expand AOS-S port-list syntax (``1-24``,
  ``A1,A2``, ``1/1-1/24``) into individual port names.
* :func:`_mask_to_prefix` — dotted-decimal mask -> CIDR prefix length
  (shared utility, kept on the parse side because the render path
  emits CIDR directly and never converts back to dotted form).
"""

from __future__ import annotations

import ipaddress
import logging
import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from ..._radius_secrets import AOSS_ENVELOPE
from ..._tier3_detection import (
    is_an_aoss_section_line,
    left_out_rows,
    row_that_holds_the_job,
    unread_top_level_rows,
)
from ..._user_secrets import AOSS_ENCRYPTED
from ...canonical.intent import (
    DISCARD_HOP,
    CanonicalDHCPPool,
    CanonicalDHCPRange,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalLAG,
    CanonicalLocalUser,
    CanonicalRADIUSServer,
    CanonicalSNMP,
    CanonicalSNMPTrapHost,
    CanonicalSNMPv3User,
    CanonicalStaticRoute,
    CanonicalVlan,
    CanonicalVRRPGroup,
)
from ...limits import census, charge, distinct, tick, ticked
from .._address_lines import AddressLines
from .._dhcp_pools import as_text
from .._helpers import (
    Communities,
    GrowingIndex,
    _coalesce_vlan_ids,
    _mask_to_prefix,
    _parse_vlan_list,
    a_few_named,
    community_access,
)
from .._input_shape import detect_input_shape
from .._scanner import Body, ends_anywhere, without_text_bodies
from .._server_groups import rows_of_server_groups
from .._snmp_reach import (
    ANSWERED_IN_V3_ONLY,
    LISTED_WITH_THE_AGENT,
    every_user_left_out,
    rows_with,
    says_nothing,
)
from ..base import ParseError
from .management_plane import MANAGEMENT_LINE_RE as _MANAGEMENT_LINE_RE
from .management_plane import ManagementPlane
from .port_names import one_spelling

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Top-level regex constants
# ---------------------------------------------------------------------------


# Capture the whole remainder (quoted-with-escapes or bare); ``_unquote``
# strips the outer pair and reverses ``\"`` / ``\\`` escapes.  A prior
# ``"?([^"\n]+)"?`` form truncated at the first *inner* ``\"`` and so
# shredded any name/description containing an embedded quote.  The capture
# starts with ``\S`` (disjoint from the preceding ``\s+``) and carries no
# ``$`` anchor, so ``\s+`` and ``.`` can never both match a run of spaces
# under backtracking — avoids the ``py/polynomial-redos`` shape a
# ``\s+(.+)$`` form would introduce.
_HOSTNAME_RE = re.compile(r"^hostname\s+(\S.*)", re.IGNORECASE)
# Capture the quoted community token.  AOS-S: `snmp-server community "public" Operator`
# ``snmp-server community <name> [operator | manager] [restricted |
# unrestricted]``: the name and the rest of its line.
_SNMP_COMMUNITY_LINE_RE = re.compile(
    r'^snmp-server\s+community\s+"?([^"\s]+)"?(.*)', re.IGNORECASE,
)
#: The words of a community line that say its access.  A community is
#: ``restricted`` (read-only) where neither is given, and
#: ``unrestricted`` is read and set (HPE, ``snmp-server community``).
#: ``operator`` (the default) and ``manager`` name the MIB view the
#: community reads, which the tree has no place for: it is not carried,
#: and the vendor page says so.  Any other word is not read.
_COMMUNITY_RO = frozenset({
    "operator", "manager", "restricted",
    "operator restricted", "manager restricted",
})
_COMMUNITY_RW = frozenset({
    "unrestricted", "operator unrestricted", "manager unrestricted",
})
# ``snmp-server [contact <text>] [location <text>]``: one line may set
# both (HPE prints ``snmp-server contact "IT" location "1OG"``).  A
# quoted value ends at the quote no backslash escapes (as ``_unquote``
# reads one) and the next keyword may follow; a bare one is the rest of
# the line, as before.  The repeat inside the quotes is possessive
# (``*+``): a repeat of a group keeps a record of every time round
# until the match ends, and one long quoted value held some 180 bytes
# for each of its characters.  Giving a character back cannot make a
# match here: the closing quote is a quote no backslash escapes.
_SNMP_SYSTEM_RE = re.compile(
    r'^snmp-server[^\S\n]+(?=(?:contact|location)[^\S\n])', re.IGNORECASE,
)
_SNMP_SYSTEM_FIELD_RE = re.compile(
    r'(contact|location)[^\S\n]+'
    r'(?:"((?:[^"\\\n]|\\.)*+)"[^\S\n]*|(\S.*))',
    re.IGNORECASE,
)
# SNMPv3 user grammar on Aruba AOS-S (observed on 2930F/3810M):
#
#   snmpv3 user "<name>" auth {md5|sha} "<pass>" priv {des|aes} "<pass>"
#   snmpv3 group "<group>" user "<name>" sec-model ver3
#
# The grammar uses an `snmpv3` keyword (not `snmp-server`) and
# quotes the user + passphrase tokens.  Auth/priv clauses both
# optional — noAuthNoPriv expressible.  The group binding is on a
# separate line; parser collects both lines and merges.  The pattern
# takes ``sha256``, ``aes128``, ``aes192`` and ``aes256`` as well, which
# the syntax does not name (a user line this codec wrote up to 0.8.2
# could hold ``sha256``, ``aes192`` or ``aes256``).
_SNMPV3_USER_RE = re.compile(
    r'^snmpv3\s+user\s+"?([^"\s]+)"?'
    r'(?:\s+auth\s+(md5|sha|sha256)\s+"?([^"\s]+)"?)?'
    r'(?:\s+priv\s+(des|aes|aes128|aes192|aes256)\s+"?([^"\s]+)"?)?'
    r'\s*$',
    re.IGNORECASE,
)
_SNMPV3_GROUP_BIND_RE = re.compile(
    r'^snmpv3\s+group\s+"?([^"\s]+)"?\s+user\s+"?([^"\s]+)"?'
    r'\s+sec-model\s+ver3\s*$',
    re.IGNORECASE,
)
# ``snmpv3 enable`` turns SNMPv3 on: the command enables "the switch to
# receive SNMPv3 messages" (HP ProCurve Management and Configuration
# Guide, "Configuring SNMPv3"), and ``no snmpv3 enable`` turns it off;
# the later of the two lines is what the switch runs.  Typed at the CLI
# the command starts a dialog that configures initial users; in a
# config it is a line, printed ahead of the users.  A user of a switch
# that has no such line is one it holds and answers no one as: left
# out, and said (:func:`parse_intent`).
_SNMPV3_ENABLE_RE = re.compile(r'^(no\s+)?snmpv3\s+enable\s*$', re.IGNORECASE)
# ``[no] snmpv3 only``: "the switch will reject all non-SNMPv3
# messages".  ``[no] snmpv3 restricted-access``: it restricts all
# non-SNMPv3 agents "to read only access" (HP ProCurve Management and
# Configuration Guide, software K.12.XX, chapter 14).  The later line of
# each kind is what the switch runs.
_SNMPV3_REACH_RE = re.compile(
    r'^(no\s+)?snmpv3\s+(only|restricted-access)\s*$', re.IGNORECASE,
)
# ``ip authorized-managers <address> [<mask>] [access manager|operator]
# [access-method all|ssh|telnet|web|snmp|tftp]``, and ``ipv6
# authorized-managers`` in the same form: the hosts that may manage the
# switch.  With no ``access-method`` the line covers every method, and
# SNMP is SNMPv1, v2c and v3 there.  By excerpt, 16.10 and 16.11: HPE's
# Access Security Guide ("Configuring IP Authorized Managers for the
# switch") and IPv6 Configuration Guide, as their text is indexed; the
# pages themselves were not read.
_AUTHORIZED_MANAGERS_RE = re.compile(
    r'^ip(?:v6)?\s+authorized-managers\b(.*)$', re.IGNORECASE,
)
#: The methods a line may name that are not SNMP: a list for one of them
#: alone limits nobody who asks SNMP.
_NOT_SNMP = frozenset({"ssh", "telnet", "web", "tftp"})


def _limits_snmp(words: list[str]) -> bool:
    """Whether an ``authorized-managers`` line of *words* limits who may
    ask SNMP: it names no method, or one that is not known to be
    another than SNMP."""
    low = [word.lower() for word in words]
    if "access-method" not in low:
        return True
    named = low[low.index("access-method") + 1:]
    return not named or named[0] not in _NOT_SNMP


#: What a row of a statement no reader takes says beside its words, where
#: the statement may limit who may ask SNMP.  No manual page read says
#: what ``no snmp-server enable`` does.
_MAY_LIMIT_SNMP = {
    "no snmp-server enable": (
        "SNMP may be switched off on the source, and the output answers the "
        "communities and the users it has: if it is off, take them out of "
        "the output"
    ),
}
#: The same for the hosts that may manage the switch.  What the list
#: means for SNMP the communities' and the users' own rows say.
_THE_MANAGERS = (
    "the hosts that may manage the source; the output holds no such list, "
    "so set one on the target"
)
_SAID_OF_MANAGERS = {
    "ip authorized-managers": _THE_MANAGERS,
    "ipv6 authorized-managers": _THE_MANAGERS,
}
# A host the switch sends SNMPv3 notifications to is three lines, each
# naming the next (HP ProCurve Management and Configuration Guide,
# "Configuring SNMPv3 notification"; Aruba 2530 Management and
# Configuration Guide, "Configuring SNMPv3 notifications (CLI)"):
#
#   snmpv3 notify "<name>" tagvalue "<tag>" [type trap|inform]
#   snmpv3 targetaddress "<name>" params "<params>" <address> taglist "<tag>"
#   snmpv3 params "<params>" user "<user>" sec-model ver3
#       message-processing ver3 noauth|auth|priv
#
# A target address is sent notifications where a notify entry's tag is
# on its list, as the user and at the level its parameters name.  Only
# these forms are read: a target address with more on its line (a
# filter, a port, another tag) and parameters of another model are
# lines no reader takes, and say so.  The guides print
# ``msg-processing`` in the syntax and a switch's printout
# ``message-processing``: both are read.  A notify entry of ``type
# inform`` is no line a reader takes: an SNMPv3 inform is sent as a
# user of the receiver's engine (the receiver is authoritative for an
# acknowledged notification, RFC 3414), which the tree does not hold.
_SNMPV3_NOTIFY_RE = re.compile(
    r'^snmpv3[ \t]+notify[ \t]+"?([^"\s]+)"?[ \t]+tagvalue[ \t]+"?([^"\s]+)"?'
    r'(?:[ \t]+type[ \t]+(trap|inform))?[ \t]*$',
    re.IGNORECASE,
)
_SNMPV3_TARGET_RE = re.compile(
    r'^snmpv3[ \t]+targetaddress[ \t]+"?([^"\s]+)"?[ \t]+params[ \t]+"?([^"\s]+)"?'
    r'[ \t]+(\d{1,3}(?:\.\d{1,3}){3})[ \t]+taglist[ \t]+"?([^"\s]+)"?[ \t]*$',
    re.IGNORECASE,
)
_SNMPV3_PARAMS_RE = re.compile(
    r'^snmpv3[ \t]+params[ \t]+"?([^"\s]+)"?[ \t]+user[ \t]+"?([^"\s]+)"?'
    r'[ \t]+sec-model[ \t]+ver3[ \t]+(?:message|msg)-processing[ \t]+ver3'
    r'[ \t]+(noauth|auth|priv)[ \t]*$',
    re.IGNORECASE,
)
# ``snmp-server host <address> [community] <community> [trap-level
# <level>] [inform ...]``: the community the host's traps are sent
# with is on its line, quoted or not, after the word ``community``
# where the switch prints one: a quoted one up to the quote no
# backslash escapes, as the renderer writes it (``_unescape``), or one
# word.
_SNMP_HOST_RE = re.compile(
    r'^snmp-server\s+host\s+(\d+\.\d+\.\d+\.\d+)'
    r'(?:\s+community(?=\s))?'
    r'(?:\s+(?:"((?:[^"\\\n]|\\.)*+)"|([^"\s]+)))?',
    re.IGNORECASE,
)
#: The words that can stand after a host's address where no community
#: is named: they are the line's other settings (and the word
#: ``community`` itself, where nothing follows it).
_HOST_SETTINGS = frozenset({
    "trap-level", "inform", "none", "all", "not-info",
    "critical", "debug", "community",
})
#: The settings of an inform after ``inform`` (``retries <n>``,
#: ``timeout <n>``), which the tree does not hold.
_INFORM_SETTINGS = re.compile(r"(?<!\S)(?:retries|timeout)(?!\S)", re.IGNORECASE)


def _names_a_community(line: str, host: re.Match[str]) -> bool:
    """Whether the unquoted word that *host*, a match of
    :data:`_SNMP_HOST_RE` in *line*, took after the address follows the
    word ``community``: there it is the community's name, whatever it
    spells (``community inform`` names a community ``inform``), and
    elsewhere it can be one of the line's settings."""
    if host.group(3) is None:
        return False
    return "community" in line[host.end(1):host.start(3)].lower()


def _sends_informs(line: str, host: re.Match[str]) -> bool:
    """Whether an ``snmp-server host`` *line*, *host* its match of
    :data:`_SNMP_HOST_RE`, sends its host informs: the word ``inform``
    after what the host is sent with, or where it goes (``[inform
    [retries <n>] [timeout <n>]]``).  An inform is acknowledged by the
    host, and the switch sends it again until it is: such a line is a
    host sent informs (``notification``).  Its retries and timeout are
    not held by the tree; a line that states either is a row.  A word
    that names the community (:func:`_names_a_community`) is not one
    of them."""
    first = "" if _names_a_community(line, host) else (host.group(3) or "")
    words = [first, *line[host.end():].split()]
    return any(word.lower() == "inform" for word in words)


_DEFAULT_GW_RE = re.compile(
    r"^ip\s+default-gateway\s+(\d+\.\d+\.\d+\.\d+)", re.IGNORECASE,
)
# Whether the switch routes.  HPE's AOS-S Multicast and Routing Guide
# ("IP route table", as its text is indexed): the default gateway "is
# used only when routing is not enabled on the switch".  So a switch
# that states ``ip routing`` holds its ``ip default-gateway`` and does
# not use it, and one that does not uses its gateway as its default;
# whether such a switch uses an ``ip route`` to the default as well no
# HPE page found says, and the reading that carries one default is
# taken (:func:`_one_default`).  ``no ip routing`` turns routing off,
# and the later of the two lines is what the switch runs, as with
# ``[no] snmpv3 enable``.
_IP_ROUTING_RE = re.compile(
    r"^(no[ \t]+)?ip[ \t]+routing[ \t]*$", re.IGNORECASE,
)
_IP_ROUTE_RE = re.compile(
    # Accepted Aruba forms (regex handles all via optional mask + distance):
    #   ip route DEST/PREFIX GATEWAY [distance D]
    #   ip route DEST MASK GATEWAY [distance D]
    # Group 1: destination (bare IP or CIDR).  Group 2: optional
    # dotted-decimal mask (legacy form).  Group 3: gateway IP.  Group 4:
    # optional administrative distance (canonical ``metric``) — the
    # ``distance N`` keyword form or a bare trailing integer (AOS-S accepts
    # both).  Without group 4 the route used to FAIL the end-anchor and be
    # silently dropped whole (HEAD-review Fid-F7 aruba distance-drop).  When
    # group 2 is present, group 1 is a bare IP and the mask drives the
    # canonical prefix length; when absent, group 1 is CIDR.
    r"^ip\s+route\s+(\S+)"
    r"(?:\s+(\d+\.\d+\.\d+\.\d+))?"
    r"\s+(\d+\.\d+\.\d+\.\d+)"
    r"(?:\s+(?:distance\s+)?(\d+))?"
    r"\s*$",
    re.IGNORECASE,
)
_IPV6_ROUTE_RE = re.compile(
    # ``ipv6 route <prefix>/<len> <next-hop> [distance D]`` — the IPv6 form
    # (does not overlap ``^ip route``; ``ipv6`` != ``ip``).  Group 2 is the
    # next hop, an address: a word there (``vlan``, ``blackhole``) is
    # read by :data:`_IPV6_ROUTE_NAMED_RE` or said, never taken for a
    # gateway.  Group 3 is the optional administrative distance
    # (canonical ``metric``).
    r"^ipv6\s+route\s+([0-9A-Fa-f:]+/\d+)\s+([0-9A-Fa-f]*:[0-9A-Fa-f:.]*)"
    r"(?:\s+(?:distance\s+)?(\d+))?"
    r"\s*$",
    re.IGNORECASE,
)
#: A route whose next hop is a VLAN or the discard, ``ip route <dest>
#: [<mask>] vlan <id> | blackhole [distance <d>]`` and its IPv6 form.
#: HPE: "The next-hop can be either a gateway IP address, a VLAN, or
#: the keyword "reject" or "blackhole"" (ArubaOS-Switch Multicast and
#: Routing Guide, YC.16.04).  A VLAN is read as its interface,
#: ``Vlan<id>``; ``blackhole`` as the tree's discard, :data:`DISCARD_HOP`,
#: and so is ``null-route``, the word HPE's AOS-S 16.11 guide prints in
#: its place ("or the keyword "reject" or "null-route"").
#: ``reject`` is not read: it discards with an ICMP error to the sender,
#: which the tree's one discard does not say, and the line is said
#: (:data:`_ANY_ROUTE_RE`).  An id or a distance of more digits than the
#: device takes is not read either.
_IP_ROUTE_NAMED_RE = re.compile(
    r"^ip[ \t]+route[ \t]+(\S+)"
    r"(?:[ \t]+(\d+\.\d+\.\d+\.\d+))?"
    r"[ \t]+(?:vlan[ \t]+(\d{1,4})|(blackhole|null-route))"
    r"(?:[ \t]+distance[ \t]+(\d{1,3}))?"
    r"[ \t]*$",
    re.IGNORECASE,
)
_IPV6_ROUTE_NAMED_RE = re.compile(
    r"^ipv6[ \t]+route[ \t]+([0-9A-Fa-f:]+/\d+)"
    r"[ \t]+(?:vlan[ \t]+(\d{1,4})|(blackhole|null-route))"
    r"(?:[ \t]+distance[ \t]+(\d{1,3}))?"
    r"[ \t]*$",
    re.IGNORECASE,
)
#: Any other static route line -- ``reject``, a ``metric``,
#: ``tag-value`` or ``logging`` option, a next hop of no form above -- is left out and
#: said in a row, never passed in silence.  The route is in force on
#: the switch, so the row holds the job.
_ANY_ROUTE_RE = re.compile(r"^ip(?:v6)?[ \t]+route\b", re.IGNORECASE)

_VLAN_HEADER_RE = re.compile(r"^vlan\s+(\d+)\s*$", re.IGNORECASE)
# ``trunk <port-list> <name> <type>`` — AOS-S link-aggregation form.
# Examples:
#   trunk 1-4 trk1 lacp
#   trunk A1,A2 trk2 trunk
#   trunk 25,26 trk3 dt-lacp
# Types: lacp (802.3ad), trunk (static/manual), fec (HP-proprietary),
# dt-lacp (distributed-trunk LACP).
_TRUNK_LINE_RE = re.compile(
    r"^trunk\s+(\S+)\s+(\S+)\s+(\S+)\s*$", re.IGNORECASE,
)
# The switch's two accounts, one line a role (HPE Access Security
# Guide, AOS-S 16.x, "Setting passwords and usernames"):
#
#   password manager user-name "admin" sha1 "<hash>"
#   password operator user-name "monitor" plaintext "<password>"
#   password manager
#
# The last is how the switch prints a role whose password is set while
# ``include-credentials`` is off: no name, no value.  A typed line may
# leave out ``user-name`` (the names are then ``manager`` and
# ``operator``) or the value (``plaintext`` then asks for it).  The
# switch keeps ONE account a role, and a second line re-points it, so
# of several lines of a role the last is the switch's.
_PASSWORD_LINE_RE = re.compile(
    r'^password[ \t]+(manager|operator)'
    r'(?:[ \t]+user-name[ \t]+("[^"]*"|[^\s"]\S*))?'
    r'(?:[ \t]+(?!user-name(?!\S))([^\s"]\S*)(?:[ \t]+("[^"]*"|[^\s"]\S*))?)?'
    r'[ \t]*$',
    re.IGNORECASE,
)
# With ``encrypt-credentials`` on, the switch prints the same two
# accounts encrypted under its own key (HPE Access Security Guide,
# AOS-S 16.05, "Configuring Username and Password Security", Tables
# 3-5, and its example of the typed command):
#
#   encrypted-password manager user-name <name> <ciphertext>
#   encrypted-password manager U2FsdGVkX1...
#
# A line of either kind sets the role's one account, so the last line
# of a role is the switch's, whichever kind it is.
_ENCRYPTED_PASSWORD_LINE_RE = re.compile(
    r'^encrypted-password[ \t]+(manager|operator)'
    r'(?:[ \t]+user-name[ \t]+("[^"]*"|[^\s"]\S*))?'
    r'(?:[ \t]+(?!user-name(?!\S))("[^"]*"|[^\s"]\S*))?'
    r'[ \t]*$',
    re.IGNORECASE,
)
# A line whose terminal wrapped a long hash onto the next one ends with
# its algorithm, and the quoted hash is the next line that is not blank:
#
#   password manager user-name "admin" sha1
#    "deadbeef0000000000000000000000000000dead"
#
# (:func:`_hash_read`).  Without it a copy-paste of `show
# running-config` lost the account.
_PASSWORD_HASH_CONTINUATION_RE = re.compile(
    r'^\s*"([^"]+)"\s*$',
)
# The local users beside the two accounts, each in an authorization
# group (HPE Access Security Guide, AOS-S 16.x, "Configuring a local
# user for a group").  A 2530 prints the first form with
# ``include-credentials`` on, its hash wrapped onto the next line as
# above, and the second with it off; the third is typed, and asks for
# the password:
#
#   aaa authentication local-user "admin2" group "ADMINS" password sha1 "<hash>"
#   aaa authentication local-user "admin2" group "ADMINS"
#   aaa authentication local-user admin2 group Level-15 password plaintext
_LOCAL_USER_LINE_RE = re.compile(
    r'^aaa[ \t]+authentication[ \t]+local-user[ \t]+("[^"]+"|[^\s"]\S*)'
    r'[ \t]+group[ \t]+("[^"]+"|[^\s"]\S*)'
    r'(?:[ \t]+password[ \t]+([^\s"]\S*)(?:[ \t]+("[^"]*"|[^\s"]\S*))?)?'
    r'[ \t]*$',
    re.IGNORECASE,
)
# Any other line of that command: a password policy of one user
# (``aging-period``, ``min-pwd-length``, ``clear-password-history``), or
# a form the parser does not read.  It sets no account, and is said.
_LOCAL_USER_OTHER_RE = re.compile(
    r"^aaa[ \t]+authentication[ \t]+local-user(?!\S)", re.IGNORECASE,
)
# The switch's own groups ``Level-0`` to ``Level-15``, as it spells
# them: a user in ``Level-15`` has "the same access rights as the
# Manager role", one in ``Level-1`` those of the Operator role (HPE
# Access Security Guide, AOS-S 16.11, role-based access control).
_PREDEFINED_GROUP_RE = re.compile(r"Level-(1[0-5]|[0-9])")
# AOS-S RADIUS forms (16.10 Access Security Guide):
#   radius-server host <ip>
#   radius-server host <ip> key "<secret>"
#   radius-server host <ip> encrypted-key "<base64 AES-256 blob>"
#   radius-server host <ip> auth-port <N> acct-port <N>
#   radius-server host <ip> auth-port <N> acct-port <N> key "<secret>"
# Each repeated ``radius-server host <ip>`` line refines the same
# entry on the device (cumulative-update grammar) — the parser
# captures host first, then folds optional port / key clauses into
# the matching record so a key on one line + ports on another
# round-trip onto a single CanonicalRADIUSServer.
_RADIUS_HOST_RE = re.compile(
    r'^radius-server\s+host\s+(\d+\.\d+\.\d+\.\d+)'
    r'(?:\s+(.*))?'
    r'\s*$',
    re.IGNORECASE,
)
_RADIUS_AUTH_PORT_RE = re.compile(r'\bauth-port\s+(\d+)', re.IGNORECASE)
_RADIUS_ACCT_PORT_RE = re.compile(r'\bacct-port\s+(\d+)', re.IGNORECASE)
# ``key`` and ``encrypted-key`` are two words: a ``key`` that follows a
# hyphen is the end of ``encrypted-key``, whose blob the pattern before
# 2026-10 read as the literal secret.
_RADIUS_INLINE_KEY_RE = re.compile(
    r'(?<![\w-])(key|encrypted-key)\s+"?([^"]*)"?\s*$',
    re.IGNORECASE,
)
# Global shared-secret fallback (applies to hosts without inline key):
#   radius-server key "<secret>"
# and its stored form, read the same way as the host line's
# ``encrypted-key``.  HPE documents both: the 16.05 Access Security
# Guide gives ``encrypted-key`` in the global ``radius-server`` syntax
# of its RADIUS chapter, and lists ``radius-server encrypted-key`` in
# its ``encrypt-credentials`` table of affected commands:
#   radius-server encrypted-key "<blob>"
_RADIUS_KEY_GLOBAL_RE = re.compile(
    r'^radius-server\s+(key|encrypted-key)\s+"?([^"]*)"?\s*$',
    re.IGNORECASE,
)


def _radius_key(word: str, value: str) -> str:
    """The canonical value of ``key "<secret>"`` or ``encrypted-key "<blob>"``.

    ``encrypted-key`` is AES-256 under the switch's ``encrypt-credentials``
    key (16.10 Access Security Guide): a form only AOS-S reads, carried
    behind :data:`AOSS_ENVELOPE` so that no other platform takes it for
    the secret.
    """
    value = value.strip().strip('"')
    if value and word.lower() == "encrypted-key":
        return f"{AOSS_ENVELOPE}{value}"
    return value
_AOS_TRUNK_TYPE_TO_MODE = {
    "lacp": "active",
    "dt-lacp": "active",
    "trunk": "static",
    "fec": "static",
}
# Interface header regex.
#
# AOS-S native port-name forms in the real-capture corpus include:
#   * bare numeric: ``1``, ``25``, ``42``
#   * letter-prefix uplink: ``A1``, ``B2``
#   * stacked slot/port: ``1/1``, ``2/24``
#   * stacked letter-uplink: ``1/A1``
#   * trunk aliases: ``Trk1``, ``Trk10``
#
# In addition, the parser is exercised cross-vendor by Phase 4
# bidirectionality fixtures: a JunOS, IOS-XE, or Cisco-CLI capture
# fed through detection may end up in this codec when the device
# class disagrees with the wire format.  Earlier the regex demanded
# at most one ``/`` segment, a mandatory trailing digit, and no
# hyphen / dot — which silently dropped legitimate cross-vendor
# names like ``ge-0/0/1``, ``ge-0/0/1.100``, ``irb``, ``irb.100``,
# ``GigabitEthernet0/0/0``, ``TenGigabitEthernet1/0/1``,
# ``Port-channel1``, ``Port-Channel10``.  See Phase 4 finding 1 in
# ``tests/fixtures/real/phase4_findings_juniper_junos.md`` (~40
# affected cells) and the rank-1 row in
# ``tests/fixtures/real/PHASE4_RECONCILIATION.md``.
#
# The widened pattern accepts any token starting with an
# alphanumeric followed by alphanumerics, ``.``, ``/``, or ``-``.
# Underscore is intentionally excluded — AOS-S does not use it.
#
# Follow-up: ``_parse_port_list`` / ``_expand_port_range`` below
# split tokens containing ``-`` as ranges.  If a future cross-vendor
# capture surfaces a hyphenated name inside a ``vlan ... untagged
# <list>`` directive (e.g. ``untagged Port-channel1``) it would be
# shredded into ``["Port", "channel1"]``.  This regex fix does not
# address that path; the port-list expansion remains numeric-/
# letter-uplink-shaped per AOS-S native forms.
_IFACE_HEADER_RE = re.compile(
    r'^interface\s+("?[A-Za-z0-9][A-Za-z0-9./\-]*"?)\s*$', re.IGNORECASE,
)

_VLAN_NAME_RE = re.compile(r"^name\s+(\S.*)", re.IGNORECASE)
_UNTAGGED_RE = re.compile(r"^(no\s+)?untagged\s+(.+)$", re.IGNORECASE)
_TAGGED_RE = re.compile(r"^(no\s+)?tagged\s+(.+)$", re.IGNORECASE)
_IP_ADDR_CIDR_RE = re.compile(
    r"^ip\s+address\s+(\d+\.\d+\.\d+\.\d+)/(\d+)(?!\S)", re.IGNORECASE,
)
_IP_ADDR_MASK_RE = re.compile(
    r"^ip\s+address\s+(\d+\.\d+\.\d+\.\d+)\s+(\d+\.\d+\.\d+\.\d+)(?!\S)",
    re.IGNORECASE,
)
#: ``ip address dhcp-bootp`` in a ``vlan`` stanza: the VLAN's
#: interface takes its address from a DHCP (or BOOTP) server -- a
#: switch's factory configuration has it in VLAN 1.  The VLAN's
#: ``Vlan<N>`` interface is made for it, a DHCP client
#: (``CanonicalInterface.dhcp_client``).  Up to 0.8.2 the line was not
#: read, and no interface was made, in a job that said nothing.
_IP_ADDR_DHCP_RE = re.compile(r"^ip[ \t]+address[ \t]+dhcp-bootp$", re.IGNORECASE)
#: ``ipv6 address <addr>/<prefix>``, or ``ipv6 address fe80::1
#: link-local`` and a loopback's, which are given with no length.  ``ipv6
#: address dhcp full`` and ``ipv6 address autoconfig`` state no address
#: (:mod:`.._ipv6_clients`).  What is after the address is read by its
#: words (:func:`_on_an_address_line`), as it is for IPv4.
_IPV6_ADDR_RE = re.compile(
    r"^ipv6[ \t]+address[ \t]+([0-9A-Fa-f]*:[0-9A-Fa-f:.]*)(?:/(\d+))?(?!\S)", re.IGNORECASE,
)
_IFACE_NAME_RE = re.compile(r"^name\s+(\S.*)", re.IGNORECASE)

# VRRP grammar — nested inside ``vlan N`` stanzas, with a global
# ``router vrrp`` context that enables it (:class:`_RouterVrrp`).
#
#   router vrrp
#      ipv4 enable
#      exit
#   vlan 100
#      ip address 10.0.100.1 255.255.255.0
#      vrrp vrid 10
#         owner | backup
#         virtual-ip-address 10.0.100.254
#         priority 110
#         advertise-interval 3
#         no preempt-mode
#         enable
#         exit
#      exit
#
# The forms are those of HPE's AOS-S 16.11 Multicast and Routing Guide.
# ``preempt-mode`` is on by default, so a group with no such line
# preempts.  The guide has no VRRP authentication: ``show vrrp`` counts
# as mismatched a packet whose "authentication type [is] not equal to 0
# (zero, which is no authentication)".  Up to 0.8.2 the codec wrote and
# read ``preempt``, took its absence for off, and wrote and read an
# ``authentication mode plaintext-password`` line.
#
# Aruba AOS-S only mounts VRRP inside ``vlan N`` blocks (the VLAN
# IS the SVI on this platform).  The canonical model attaches the
# group to the synthesised ``Vlan<N>`` :class:`CanonicalInterface`
# created by the SVI-absorption path — see _svi_absorption.py.
#
# The vrid header is ``vrrp vrid N`` (NO ``ip`` prefix) — verified
# against the AOS-S 16.10 "Basic configuration process" CLI reference
# (arubanetworking.hpe.com/techdocs/AOS-S/16.10/MRG) and four
# independent operator captures (E5406/5406R-ZL2/E5400 + AOS-S 16.11
# docs).  The optional ``(?:ip\s+)?`` keeps the older / mis-documented
# ``ip vrrp vrid`` form parseable too (back-compat — the codec emitted
# it through v0.1.8).  ``virtual-ip-address`` tolerates the legacy
# K.15 ``<ip> <mask>`` two-token form (mask dropped — the canonical
# carries the bare VIP); 16.x emits the bare ``<ip>``.
_VRRP_VRID_HEADER_RE = re.compile(
    r"^(?:ip\s+)?vrrp\s+vrid\s+(\d+)\s*$", re.IGNORECASE,
)
_VRRP_VIRTUAL_IP_RE = re.compile(
    r"^virtual-ip-address\s+(\S+)(?:\s+[\d.]+)?\s*$", re.IGNORECASE,
)
_VRRP_PRIORITY_RE = re.compile(
    r"^priority\s+(\d+)\s*$", re.IGNORECASE,
)
_VRRP_INTERVAL_RE = re.compile(
    r"^advertise-interval\s+(\d{1,2})\s*$", re.IGNORECASE,
)
#: ``[no] preempt-mode``, and ``[no] preempt``, which this codec wrote up
#: to 0.8.2 and no switch prints.
_VRRP_PREEMPT_RE = re.compile(r"^(no\s+)?preempt(?:-mode)?\s*$", re.IGNORECASE)

#: The switch's VRRP context, ``router vrrp``, or one of its statements
#: given from the top on one line (``router vrrp ipv4 enable``, the form
#: HPE's AOS-S 16.08 Multicast and Routing Guide types it in).
_ROUTER_VRRP_RE = re.compile(
    r"^router[ \t]+vrrp(?:[ \t]+(\S(?:.*\S)?))?$", re.IGNORECASE,
)
#: ``ipv4 enable`` in that context: the switch runs VRRP for IPv4.
_VRRP_IPV4_ENABLE_RE = re.compile(r"^(no[ \t]+)?ipv4[ \t]+enable$", re.IGNORECASE)

# A port's VLANs, stated from the port's side.  In an ``interface``
# stanza (HPE's examples print it in ``show running-config interface
# <port>``; the full config states the same under ``vlan N``):
#
#   interface 3
#      tagged vlan 10,20
#      no untagged vlan 1
#      exit
#
# and on one line at the top, for a list of ports (vendor syntax:
# ``[no] interface <port-list> <tagged | untagged | forbid> vlan
# <vlan-id-list>``):
#
#   interface 1,6,7-10 tagged vlan 1,3,5-10
#
# ``forbid`` is not read in either context, as it is not under ``vlan
# N``: it makes no membership, and GVRP is not modelled.
_PORT_VLAN_LINE_RE = re.compile(
    r"^(no[ \t]+)?(tagged|untagged)[ \t]+vlan[ \t]+(\S+)[ \t]*$", re.IGNORECASE,
)
_GLOBAL_PORT_VLAN_RE = re.compile(
    r"^(no[ \t]+)?interface[ \t]+(\S+)[ \t]+(tagged|untagged)[ \t]+vlan[ \t]+(\S+)[ \t]*$",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Where a stanza ends
# ---------------------------------------------------------------------------
#
# The switch reads a configuration as CLI commands.  A command that
# enters a context (``vlan 10``, ``interface 3``, ``oobm``) moves into
# it, ``exit`` returns to the context before, ``end`` to the Manager
# level, and a command that enters another context leaves the open
# one.  No HPE switch guide says indentation plays a part.  HPE's
# examples, and every committed capture a switch printed, indent their
# body lines and close each stanza with ``exit``; whether any release
# prints otherwise is not established.  A config that reached this
# parser through a forum, a web page or a template can have lost the
# indentation and kept the ``exit`` lines.

#: ``oobm``: the context of the out-of-band management port.
_OOBM_HEADER_RE = re.compile(r"^oobm[ \t]*$", re.IGNORECASE)

#: ``interface 1,3``: a context for several ports, which
#: :data:`_IFACE_HEADER_RE` does not take (a range, ``interface 1-4``,
#: it does).  Either is read as a context for the ports it names
#: (:func:`_parse_port_list`), and no record is named after the list.
#: The repeat of ``,<port>`` is possessive: a port given back leaves a
#: character no end of the line takes.
_PORT_LIST_HEADER_RE = re.compile(
    r"^interface[ \t]+([A-Za-z0-9][A-Za-z0-9./\-]*(?:,[A-Za-z0-9][A-Za-z0-9./\-]*)++)[ \t]*$",
    re.IGNORECASE,
)

#: ``interface loopback 1``: a loopback, as the switch prints it, with a
#: space (HPE, "Managing loopback interfaces": ``interface loopback
#: <0-7>``; the context's prompt is ``lo-1``).  :data:`_IFACE_HEADER_RE`
#: takes one word and read none of it.  ``interface loopback1`` is read
#: the same.  The record is ``loopback1``: a port name is one word.
_LOOPBACK_HEADER_RE = re.compile(
    r"^interface[ \t]+loopback[ \t]*(\d+)[ \t]*$", re.IGNORECASE,
)

#: An address on a loopback, given with no mask: "when you configure an
#: IP address for a loopback interface, you do not specify a network
#: mask" (HPE, "Configuring a loopback interface"), and the switch
#: prints it so (``ip address 10.1.1.1``).  The mask is
#: 255.255.255.255.  An IPv6 address on a loopback is given with no
#: prefix either.  Read only in a loopback's stanza
#: (:func:`_on_an_address_line`), after the forms with a mask.
_IP_ADDR_HOST_RE = re.compile(
    r"^ip[ \t]+address[ \t]+(\d+\.\d+\.\d+\.\d+)(?!\S)", re.IGNORECASE,
)

#: A line that enters a context the top of the config reads nothing
#: of.  It still ends the context that was open.  (``vlan N``,
#: ``interface X``, ``oobm`` and ``dhcp-server pool <name>`` end it as
#: lines of the top, :data:`_TOP_LEVEL_LINES`; ``interface`` is here for
#: a name the header patterns do not take.)
_OPENS_A_CONTEXT_RE = re.compile(
    r"^(?:interface[ \t]+\S+|router[ \t]+\S+|stacking|vsf"
    r"|device-profile[ \t]+\S+[ \t]+\S+)[ \t]*$",
    re.IGNORECASE,
)


def _leaves(stripped: str) -> str:
    """``"exit"`` or ``"end"`` if *stripped* is that command, in any
    letter case, and ``""`` if it is not.  HPE: ``exit`` returns to the
    context before; ``end`` to the Manager level, out of every context
    that is open."""
    word = stripped.lower()
    return word if word in ("exit", "end") else ""


#: The commands of the ``oobm`` context whose words mean something else
#: outside it (HPE: the OOBM interface's address and gateway are
#: configured "within the OOBM context"; their global forms are ``oobm
#: ip address`` and ``oobm ip default-gateway``).  None of them ends the
#: stanza, whatever it looks like: ``interface enable`` enters no
#: context there.  No AOS-S page that was read shows ``enable``,
#: ``disable`` or an ``interface`` line in the context: they are here so
#: that such a line does not end the stanza, and the renderer writes none
#: of them.
_OOBM_WORDS_RE = re.compile(
    r"^(?:ip[ \t]+(?:address|default-gateway)|enable|disable"
    r"|interface[ \t]+(?:enable|disable|speed-duplex))\b",
    re.IGNORECASE,
)

#: ``member N`` alone on its line: a stack member's own context, nested
#: in ``oobm``, with an ``exit`` of its own.
_MEMBER_BLOCK_RE = re.compile(r"^member[ \t]+\S+[ \t]*$", re.IGNORECASE)

#: ``dhcp-server pool <name>``: the context of a pool of the switch's
#: own DHCP server (HPE: ``[no] dhcp-server pool <POOL-NAME>``).  The
#: name is quoted, as the switch prints it, or a word.  What follows
#: the name on the line is a statement of the pool, given from the top
#: as the CLI takes a context's command with the context's words before
#: it; the context is not entered then.  The quoted name's repeat is
#: possessive, as :data:`_SNMP_SYSTEM_FIELD_RE`'s is, and for its reason.
_DHCP_POOL_HEADER_RE = re.compile(
    r'^dhcp-server[ \t]+pool[ \t]+("(?:[^"\\]|\\.)*+"|[^"\s]\S*)(?:[ \t]+(\S.*))?$',
    re.IGNORECASE,
)

#: Any other line of the top that begins ``dhcp-server`` and a word:
#: ``dhcp-server enable`` and ``disable`` (HPE: ``[no] dhcp-server
#: [enable | disable]``, "Defaults to disabled"), and the server's own
#: settings (``conflict-logging``, ``ping``, ``database``).  The word
#: is all of it that is read.  ``dhcp-server`` alone is a VLAN's line
#: (:data:`_VLAN_DHCP_SERVER_RE`), and no line of the top.
_DHCP_SERVER_LINE_RE = re.compile(
    r"^(no[ \t]+)?dhcp-server[ \t]+([^\s\"]+)(?![^ \t])", re.IGNORECASE,
)

#: ``dhcp-server`` alone, in a ``vlan`` stanza: the switch's DHCP server
#: serves on that VLAN.
_VLAN_DHCP_SERVER_RE = re.compile(r"^dhcp-server$", re.IGNORECASE)

#: Every pattern the top-level loop of :func:`parse_intent` reads a line
#: with.  A line one of them matches is the top's, and a stanza ends at
#: it.  It is this one tuple that :func:`_ends_the_stanza` asks, and a
#: test holds it to the patterns the loop calls.
_TOP_LEVEL_LINES: tuple[re.Pattern[str], ...] = (
    _HOSTNAME_RE,
    _SNMP_COMMUNITY_LINE_RE,
    _SNMP_SYSTEM_RE,
    _SNMP_HOST_RE,
    _SNMPV3_ENABLE_RE,
    _SNMPV3_REACH_RE,
    _AUTHORIZED_MANAGERS_RE,
    _SNMPV3_USER_RE,
    _SNMPV3_GROUP_BIND_RE,
    _SNMPV3_NOTIFY_RE,
    _SNMPV3_TARGET_RE,
    _SNMPV3_PARAMS_RE,
    _MANAGEMENT_LINE_RE,
    _IP_ROUTING_RE,
    _DEFAULT_GW_RE,
    _IPV6_ROUTE_RE,
    _IPV6_ROUTE_NAMED_RE,
    _IP_ROUTE_RE,
    _IP_ROUTE_NAMED_RE,
    _ANY_ROUTE_RE,
    _RADIUS_HOST_RE,
    _RADIUS_KEY_GLOBAL_RE,
    _PASSWORD_LINE_RE,
    _ENCRYPTED_PASSWORD_LINE_RE,
    _LOCAL_USER_LINE_RE,
    _LOCAL_USER_OTHER_RE,
    _TRUNK_LINE_RE,
    _GLOBAL_PORT_VLAN_RE,
    _OOBM_HEADER_RE,
    _ROUTER_VRRP_RE,
    _DHCP_POOL_HEADER_RE,
    _DHCP_SERVER_LINE_RE,
    _VLAN_HEADER_RE,
    _LOOPBACK_HEADER_RE,
    _PORT_LIST_HEADER_RE,
    _IFACE_HEADER_RE,
)


def _ends_the_stanza(line: str, stripped: str) -> bool:
    """Whether *line*, met in the body of a ``vlan``, ``interface`` or
    ``vrrp vrid`` stanza, ends it.  The line is then read again at the
    top of the config.  (``exit`` and ``end`` are not asked about here:
    each ends the stanza, and is used up -- :func:`_leaves`.)  The
    ``oobm`` stanza asks it too, of a line that is no word of its own
    (:func:`_past_the_oobm_stanza`).

    A line that begins with white space is the stanza's.  A line in
    column 0 ends the stanza if it enters a context
    (:data:`_OPENS_A_CONTEXT_RE`) or if the top of the config has a
    handler for it (:data:`_TOP_LEVEL_LINES`).  Any other line in column
    0 is the stanza's: read if it is one of the stanza's own lines,
    passed if not.  So ``vlan 2`` / ``name "VLAN2"`` / ``untagged A1`` /
    ``exit``, every line at column 0, is the stanza it is indented.

    A line of the top's inside a stanza that has lost its indentation
    (``ip route ...`` between two of a VLAN's lines) is read as the
    line it is, and the stanza ends there: the lines after it are read
    at the top.  Whether the switch stays in the VLAN's context after
    such a command is not established.

    Args:
        line: The line as the config has it.
        stripped: The same line without its white space at either end.
    """
    if line[0].isspace():
        return False
    return bool(_OPENS_A_CONTEXT_RE.match(stripped)) or any(
        pattern.match(stripped) for pattern in _TOP_LEVEL_LINES
    )


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def _unescape(value: str) -> str:
    """Reverse :func:`~netcanon.migration.codecs.aruba_aoss.render._esc`.

    Single left-to-right pass: a backslash consumes the next character
    literally (``\\\\`` → ``\\``, ``\\"`` → ``"``), the exact inverse of
    doubling backslashes then escaping quotes.  A trailing lone backslash
    is emitted verbatim."""
    out: list[str] = []
    i = 0
    n = len(value)
    while i < n:
        c = value[i]
        if c == "\\" and i + 1 < n:
            out.append(value[i + 1])
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _unquote(s: str) -> str:
    """Strip surrounding ASCII quotes and reverse render-side escaping.

    AOS-S free-text values (hostname / vlan name / interface description)
    are emitted double-quoted with ``\\"`` / ``\\\\`` escapes (see
    ``render._esc``); this strips the outer pair and reverses those
    escapes so a value containing a quote or backslash round-trips
    byte-stable.  A bare (unquoted) value — as some real AOS-S captures
    emit — is returned stripped, unescaped-as-is."""
    s = s.strip()
    if len(s) >= 2 and s.startswith('"') and s.endswith('"'):
        return _unescape(s[1:-1])
    return s


def _word(token: str | None) -> str:
    """*token* without the quotes around it, if it has them: a user's
    name or a hash, which the renderer writes between quotes and never
    escapes.  ``""`` for no token."""
    if token and len(token) >= 2 and token[0] == '"' and token[-1] == '"':
        return token[1:-1]
    return token or ""


def _hash_read(alg: str | None, token: str | None, lines: list[str], at: int) -> tuple[str, int]:
    """An account's ``hashed_password`` as the line at *at* gives it,
    and the index of the line to read next.

    Args:
        alg: The algorithm the line names, or ``None``: the switch
            printed that a password is set and not what it is.
        token: The value after the algorithm, or ``None``.  A line that
            ends with its algorithm had its value wrapped onto the next
            line that is not blank, if that line is a quoted value and
            nothing else (``_PASSWORD_HASH_CONTINUATION_RE``).
        lines: The config's lines.
        at: The index of the line.

    Returns:
        ``""`` for no algorithm; ``"<alg>:<value>"``; or ``"<alg>:"``
        for an algorithm with no value (a typed ``plaintext``, which
        asks for it, or a hash a paste lost), which holds no secret
        either.
    """
    if not alg:
        return "", at + 1
    if token is not None:
        return f"{alg.lower()}:{_word(token)}", at + 1
    after = at + 1
    while after < len(lines) and not lines[after].strip():
        tick()
        after += 1
    if after < len(lines):
        wrapped = _PASSWORD_HASH_CONTINUATION_RE.match(lines[after])
        if wrapped:
            return f"{alg.lower()}:{wrapped.group(1)}", after + 1
    return f"{alg.lower()}:", at + 1


def _privilege_of_group(group: str) -> int:
    """The privilege level a local user in *group* is read at: ``N`` in
    the switch's own ``Level-N``, and 1 in any other.  What another
    group allows is in its ``aaa authorization group`` rules, which are
    not translated; and the default groups ``manager`` and ``operator``
    are read at 1 as well, the level with the fewer rights."""
    level = _PREDEFINED_GROUP_RE.fullmatch(group)
    return int(level.group(1)) if level else 1


def _groups_with_a_rule(lines: list[str]) -> frozenset[str]:
    """The groups that have an ``aaa authorization group "<name>" <seq>
    match-command <command> permit|deny`` line.

    A user in ``Level-15`` has the manager's rights by the group the
    switch ships.  That a rule takes any of them is a reading and not a
    documented fact: no page of HPE's was found that says what a rule
    does to that group.  So a config that states one is not taken for one
    that does not, and the group's users are read at level 1.
    """
    ruled: set[str] = set()
    for line in ticked(lines):
        words = line.split()
        if (
            len(words) > 4
            and [word.lower() for word in words[:3]] == ["aaa", "authorization", "group"]
        ):
            ruled.add(_word(words[3]))
    return frozenset(ruled)


#: AOS-Switch (ProVision) release from the ``Created on release #`` banner
#: comment, e.g. ``; JL258A Configuration Editor; Created on release
#: #WC.16.10.0005`` → ``WC.16.10.0005``.  Rendered templates omit the
#: release token (``Created via template render``) → honest ``""``.
_VERSION_RE = re.compile(r"Created on release #(\S+)", re.MULTILINE)


def _extract_version(raw: str) -> str:
    """Return the AOS-Switch release from the config-editor banner comment.

    Stored as :attr:`CanonicalIntent.source_version` (metadata only); the
    render path does not echo it, so it is informational.  Returns ``""``
    when no release banner is present.
    """
    m = _VERSION_RE.search(raw)
    return m.group(1) if m else ""


def _dest_to_cidr(dest: str) -> str:
    """Accept either ``A.B.C.D/N`` or just ``A.B.C.D``; default /32."""
    if "/" in dest:
        return dest
    return dest + "/32"


#: AOS-S native port-shape recogniser — used to gate range-expansion
#: when the token contains ``-``.  AOS-S native port names have one
#: of these shapes (see :mod:`.port_names` ``classify_port_name``):
#:   * bare digits             -- ``24``        standalone
#:   * stack/port              -- ``1/24``      stacked plain
#:   * stack/letter+digits     -- ``1/A1``      stacked letter-slot
#:   * letter+digits           -- ``A1``        letter-prefix uplink
#:   * trunk                   -- ``Trk1``      LAG (case-insensitive)
#: Foreign port names from cross-vendor renders (Junos ``xe-0/0/0``,
#: Cisco ``GigabitEthernet1/0/1``, Arista ``Ethernet1``) take other
#: shapes and must NOT be range-expanded — see commit fixing
#: ``tagged xe-0/0/0,xe-0/0/2`` getting shredded into
#: ``["xe", "0/0/0", "0/0/2"]`` on parse-back.
_AOS_PORT_SHAPE_RE = re.compile(
    r"^(?:[Tt][Rr][Kk]\d+|\d+(?:/[A-Za-z]?\d+)?|[A-Za-z]\d+)$",
)

def _parse_port_list(text: str) -> list[str]:
    """Expand AOS-S port-list syntax into individual port names.

    Handles ``1-24``, ``1,3,5``, ``A1-A4``, ``1,3-5,A1``.
    Preserves order; de-duplicates.

    Range-expansion is gated on the lo/hi halves both matching an
    AOS-S native port shape (:data:`_AOS_PORT_SHAPE_RE`).  This keeps
    foreign-vendor port names that contain hyphens (Junos
    ``xe-0/0/0``, Cisco breakout ``Hu1/0/1.1`` style) intact when
    they appear in a cross-vendor round-trip — the round-trip
    renderer emits them comma-joined, and AOS-S range syntax never
    legitimately produces a token whose lo half is a non-numeric
    bare-letter prefix like ``xe``.  Pre-fix, the parser shredded
    ``xe-0/0/0`` into ``["xe", "0/0/0"]`` because ``-`` was treated
    as a range delimiter unconditionally; this broke
    ``vlans[].tagged_ports`` and ``lags[].members`` round-trip on
    every Junos-source -> Aruba-target cell in the Phase 4 mesh.
    """
    result: list[str] = []
    seen: set[str] = set()
    for token in text.split(","):
        token = token.strip()
        if not token:
            continue
        if "-" in token:
            lo, hi = token.split("-", 1)
            lo, hi = lo.strip(), hi.strip()
            # Only treat as a range if BOTH endpoints match the
            # AOS-S native port-shape grammar.  Foreign-vendor names
            # like ``xe-0/0/0`` have an alpha lo half that doesn't
            # match the shape regex, so they fall through to the
            # single-token branch and survive round-trip intact.
            if _AOS_PORT_SHAPE_RE.match(lo) and _AOS_PORT_SHAPE_RE.match(hi):
                expanded = _expand_port_range(lo, hi)
                for p in expanded:
                    if p not in seen:
                        seen.add(p)
                        result.append(p)
                continue
            # Not a range — treat the whole token as a single port name.
            if token not in seen:
                seen.add(token)
                result.append(token)
        else:
            if token not in seen:
                seen.add(token)
                result.append(token)
    # A LAG has one name in the tree, whatever case the line has it in.
    return list(dict.fromkeys(one_spelling(name) for name in result))


def _expand_port_range(lo: str, hi: str) -> list[str]:
    """Expand an AOS-S port range into individual port names.

    Handles every real-world AOS-S port-naming form surfaced by the
    real-capture corpus:

      * ``1-24``        — pure numeric (2920, 2930F standalone)
      * ``A1-A4``       — letter-prefix uplinks (same-member letter slot)
      * ``1/1-1/24``    — stacked switch, member/port (2930M + 3810M stacks)
      * ``1/A1-1/A4``   — stacked switch, member/letter-port (uplink module
                          on a stack member)
      * ``2/1-2/48``    — second stack member

    Trailing digits vary; everything else must match between lo and
    hi.  A range is the ports it names, however many: nothing here
    knows which ports the switch has.  What it makes is counted
    before it is made, and a range past the limit in force is
    refused (:class:`~netcanon.migration.limits.LimitExceeded`).
    Up to 0.7.7 a range of more than 1,025 ports was read as its two
    end ports, in a job that said nothing of it.

    Pre-:commit: WC.16.11.0025 2930M fixture landing, the old
    regex ``^([A-Za-z]*)(\\d+)(?:/(\\d+))?$`` silently dropped the
    slot prefix when expanding ``1/1-1/47`` (produced ``["1"]``) and
    failed to match ``1/A1-1/A4`` at all (returned the two endpoints
    verbatim, losing intermediate ports).  Both bugs had slipped
    past the round-trip-stable invariant because the format path
    was symmetrically broken.  Symptomatic VLANs in several shipped
    Aruba fixtures had near-empty port-membership lists on parse;
    the canonical coverage was materially under-reported.
    """
    # ``(?<!\d)``: the number begins where the trailing digits begin,
    # which is where the lazy prefix would stop anyway -- but without
    # it a token of digits and then a letter is tried at every digit.
    m_lo = re.match(r"^(.*?)(?<!\d)(\d+)$", lo)
    m_hi = re.match(r"^(.*?)(?<!\d)(\d+)$", hi)
    if not m_lo or not m_hi:
        return [lo, hi]   # no trailing digits — pass through as-is
    prefix_lo, num_lo = m_lo.group(1), int(m_lo.group(2))
    prefix_hi, num_hi = m_hi.group(1), int(m_hi.group(2))
    if prefix_lo != prefix_hi or num_hi < num_lo:
        return [lo, hi]
    # Counted before the names are made, whatever the line then does
    # with them: ``1-999999999`` is a billion ports in a dozen bytes,
    # and is refused here before one of them is made.  Then the
    # DIFFERENT ports that ranges have named so far: a range can name
    # ports no device has, and every one of them is a port to
    # everything that reads the tree.  (What a range makes before that
    # second count is what the first one charged.)
    charge("memberships", num_hi - num_lo + 1, f"{lo}-{hi}")
    names = [f"{prefix_lo}{n}" for n in range(num_lo, num_hi + 1)]
    distinct("ports", names, f"{lo}-{hi}")
    return names


def _stated_once(items: list, key) -> list:
    """*items* without the later of two that have one *key*, in the
    order they were stated."""
    kept: dict = {}
    for item in items:
        kept.setdefault(key(item), item)
    return list(kept.values())


def _a_record_for_every_port_named(intent: CanonicalIntent, also: Iterable[str] = ()) -> None:
    """Give a record to every port the config names and no ``interface``
    stanza configures.

    The device prints an ``interface`` stanza only for a port that has
    a setting of its own.  Every other port is in the config all the
    same: in the ``untagged`` and ``tagged`` lists of its VLANs, or on
    a ``trunk`` line as a member of a LAG.  A port-centric target
    writes a port's VLANs and its LAG on the port's own stanza, from
    its record, so a port with no record is a port in no line of that
    output -- its memberships with it, in a job that reports nothing.

    The record is the one a stanza with no lines would have made (a
    port is enabled unless a line says otherwise, and its type comes
    from its name), so that a config and its own rendering parse
    alike.  Records go on the end, in the order an operator would
    count the ports.

    Called once the lists have been counted (``census``): a port named
    here was held to the ``ports`` limit while it had no record, and
    each record is counted as it is made (``CanonicalInterface``).
    Nothing is made from a few bytes that the lists do not already
    hold a name for.

    Args:
        intent: The tree, its lists read.
        also: Ports the config names that no list holds any longer: a
            port a VLAN listed both tagged and untagged, in neither
            list now (``_Memberships.one_participation``).
    """
    from ...canonical.transforms import _natural_port_sort_key

    have = {iface.name for iface in intent.interfaces}
    named: set[str] = set(also)
    for vlan in intent.vlans:
        named.update(vlan.untagged_ports)
        named.update(vlan.tagged_ports)
    member_of: dict[str, str] = {}
    for lag in intent.lags:
        for member in lag.members:
            member_of.setdefault(member, lag.name)
    named.update(member_of)
    for name in sorted(named - have, key=_natural_port_sort_key):
        tick()
        intent.interfaces.append(CanonicalInterface(
            name=name,
            enabled=True,
            interface_type=_infer_iface_type(name),
            lag_member_of=member_of.get(name),
        ))


def _one_name_per_lag(intent: CanonicalIntent) -> None:
    """Give a LAG one name everywhere the tree refers to it.

    The device writes one LAG two ways: ``trunk 51-52 trk1 lacp`` where
    it is defined, and ``Trk1`` where a VLAN lists it or an ``interface
    Trk1`` stanza configures it.  AOS-S names have no letter case, so
    that is one LAG -- but two names in the tree are two ports to
    everything downstream: the rename map has a key for each, an entry
    for one leaves the other where it was, and anything that counts
    source names on a target counts two (the rename modal showed the
    LAG as a collision and would not apply).

    The one name is ``trk<n>``, in lower case
    (:func:`~.port_names.one_spelling`): what a ``trunk`` line the
    device printed says, and so what the tree has always called the
    LAG.  It does not depend on a definition being in the text, nor on
    how a hand spelt one: ``TRK1`` on a ``trunk`` line is the same
    LAG, and a name that is not a trunk's (``A1``) is nobody's other
    spelling.  The renderer writes each form where the device does,
    whatever the tree holds.

    The lines that hold most references are read that way to begin
    with -- a port list, a ``trunk`` line, an ``interface`` header --
    so that what the parser does with a name while it reads (a port
    moved by a later ``untagged``, a stanza met twice) is done to one
    name.  This pass is for every other place a port name is kept, by
    the same sweep the port translator uses: it cannot be a field
    short of it.  AOS-S has no unit suffix, so none is followed.
    """
    from ...canonical.port_names import rewrite_port_names

    rewrite_port_names(intent, one_spelling, units=False)
    # Two lines of one stanza can name a port twice between them.
    for vlan in intent.vlans:
        vlan.tagged_ports = list(dict.fromkeys(vlan.tagged_ports))
        vlan.untagged_ports = list(dict.fromkeys(vlan.untagged_ports))


#: What the SNMPv3 user index reads while a config has no SNMP section.
_NO_USERS: list[CanonicalSNMPv3User] = []


def _build_lag_from_trunk_line(m: re.Match[str]) -> CanonicalLAG | None:
    """Convert a ``trunk <ports> <name> <type>`` regex match to a CanonicalLAG."""
    port_list_text, trunk_name, trunk_type = m.group(1), m.group(2), m.group(3)
    members = _parse_port_list(port_list_text)
    mode = _AOS_TRUNK_TYPE_TO_MODE.get(trunk_type.lower(), "static")
    return CanonicalLAG(
        name=one_spelling(trunk_name),
        members=members,
        mode=mode,
    )


def _infer_iface_type(name: str) -> str:
    """Best-effort IANA ifType from the port name."""
    lower = name.lower()
    if lower.startswith("trk"):
        return "ianaift:ieee8023adLag"
    if lower.startswith("vlan"):
        return "ianaift:l3ipvlan"
    if re.fullmatch(r"loopback\d+", lower):
        # The record ``interface loopback <N>`` makes.
        return "ianaift:softwareLoopback"
    return "ianaift:ethernetCsmacd"


# ---------------------------------------------------------------------------
# Stanza parsers
# ---------------------------------------------------------------------------


def _stated_since(ports: list[str], gone: dict[str, int]) -> list[str]:
    """*ports* without the entries a ``no`` line took out: for each
    port in *gone*, those above the place the list had reached when
    its last ``no`` line was read.  An entry stated after that line is
    kept, as it was when the line removed what it found."""
    return [port for at, port in enumerate(ports) if at >= gone.get(port, 0)]


#: A command word of a VRRP group's body as a row may show it: a word
#: of letters, digits and dashes, never a value.
_VRRP_BODY_WORD_RE = re.compile(r"[a-z][a-z0-9-]{0,39}")


class _VrrpBody:
    """What the ``vrrp vrid`` stanzas of a config state that the tree
    does not hold (:func:`_parse_vrrp_group_stanza`), for the rows of
    ``dropped_tier3_sections`` (:meth:`rows`, :meth:`left_out`).

    Each group is named ``vlan <id> vrrp vrid <n>``; a row names a few
    and counts the rest, and shows no value.

    Args:
        on: Whether the switch runs VRRP for IPv4 (:class:`_RouterVrrp`).
            Where it does not, every group is left out.
    """

    def __init__(self, on: bool = True) -> None:
        self._on = on
        # Each kind of line not read, with the groups that state it.
        self._unread: dict[str, dict[str, None]] = {}
        # The groups whose last ``enable`` / ``disable`` is ``disable``.
        self._disabled: dict[str, None] = {}
        # The other groups of a switch that does not run VRRP.
        self._off: dict[str, None] = {}
        # The groups that state neither.
        self._no_word: dict[str, None] = {}

    def unread(self, stripped: str, where: str) -> None:
        """Say the line *stripped* of the group *where*, by its command
        word (two where the first is ``no``); a line whose first word is
        not shaped like one is counted under ``a line``."""
        words = stripped.lower().split()
        kind = words[0] if _VRRP_BODY_WORD_RE.fullmatch(words[0]) else ""
        if kind == "no" and len(words) > 1 and _VRRP_BODY_WORD_RE.fullmatch(words[1]):
            kind = f"no {words[1]}"
        self._unread.setdefault(kind or "a line", {})[where] = None

    def ended(self, where: str, state: str) -> None:
        """The group *where* ended; *state* is its last ``enable`` or
        ``disable``, or empty."""
        if state == "disable":
            self._disabled[where] = None
        elif not self._on:
            self._off[where] = None
        elif not state:
            self._no_word[where] = None

    def left_out_here(self, where: str) -> bool:
        """Whether the group *where* is left out: the source holds it
        disabled, or does not run VRRP."""
        return where in self._disabled or where in self._off

    def left_out(self) -> list[tuple[str, tuple[str, ...]]]:
        """The groups left out, as :func:`left_out_rows` takes them."""
        return [
            *(("disabled-vrrp", tuple(where.split())) for where in self._disabled),
            *(("vrrp-ipv4-off", tuple(where.split())) for where in self._off),
        ]

    def rows(self) -> list[str]:
        """A row for each kind of line not read, and one for the groups
        that state neither ``enable`` nor ``disable``."""
        rows = [
            f"vrrp vrid ... {kind}: {len(groups)} group(s) "
            f"({a_few_named(list(groups))}) state a line the tree does not "
            "hold; not translated"
            for kind, groups in self._unread.items()
        ]
        if self._no_word:
            groups = list(self._no_word)
            rows.append(
                f"vrrp vrid ... with no enable: {len(groups)} group(s) "
                f"({a_few_named(groups)}) state neither enable nor disable; "
                "whether the source runs such a group is not established, "
                "and each is translated as running"
            )
        return rows


class _RouterVrrp:
    """The switch's VRRP context: whether the switch runs VRRP for IPv4
    (:attr:`on`), where each ``router vrrp`` line's context ends
    (:attr:`ends`), and what else it states (:meth:`rows`).

    HPE's AOS-S 16.08 Multicast and Routing Guide enables VRRP on each
    router with ``router vrrp ipv4 enable`` before a VLAN's ``vrrp
    vrid`` is configured, a 16.11 printout holds it as the context
    ``router vrrp`` / ``ipv4 enable`` / ``exit``, and ``router vrrp``
    alone does not run VRRP (a report from a 15.17 switch on HPE's
    community).  A group of a switch that does not state it backs up
    nothing, and is left out (:class:`_VrrpBody`).  The last of ``ipv4
    enable`` and ``no ipv4 enable`` decides.

    Read before the walk of :func:`parse_intent`, which decides each
    group as its VLAN's stanza ends: every ``router vrrp`` line in column
    0, whose context ends where a ``vlan`` stanza's does
    (:func:`_ends_the_stanza`), so the walk meets the line at the top
    and goes on from where its context ended.

    Args:
        lines: The lines the walk is given.
    """

    def __init__(self, lines: list[str]) -> None:
        self.on = False
        #: The index of the line after each ``router vrrp`` line's
        #: context, by the index of the line.
        self.ends: dict[int, int] = {}
        # Each kind of statement of the context that is not read.
        self._unread: dict[str, None] = {}
        i = 0
        while i < len(lines):
            tick()
            line = lines[i]
            header = None if not line or line[0].isspace() else _ROUTER_VRRP_RE.match(line.strip())
            if header is None:
                i += 1
                continue
            start = i
            if header.group(1):
                self._state(header.group(1))
                i += 1
            else:
                i = self._context(lines, i + 1)
            self.ends[start] = i

    def _context(self, lines: list[str], start: int) -> int:
        """Read the context whose body starts at *start*; the index of
        the line after it."""
        i = start
        while i < len(lines):
            tick()
            line = lines[i]
            stripped = line.strip()
            if not stripped or stripped.startswith(";"):
                i += 1
                continue
            if _leaves(stripped):
                return i + 1
            if _ends_the_stanza(line, stripped):
                return i
            self._state(stripped)
            i += 1
        return i

    def _state(self, stripped: str) -> None:
        enable = _VRRP_IPV4_ENABLE_RE.match(stripped)
        if enable:
            self.on = not enable.group(1)
            return
        words = stripped.lower().split()
        kind = words[0] if _VRRP_BODY_WORD_RE.fullmatch(words[0]) else ""
        if kind == "no" and len(words) > 1 and _VRRP_BODY_WORD_RE.fullmatch(words[1]):
            kind = f"no {words[1]}"
        self._unread[kind or "a line"] = None

    def rows(self) -> list[str]:
        """A row for each kind of statement of the context not read:
        ``nonstop``, ``ipv6`` (the switch runs VRRP for IPv6, whose
        groups this parser does not read), and the like."""
        return [
            f"router vrrp ... {kind}: a setting of the switch's VRRP that "
            "the tree does not hold; not translated"
            for kind in self._unread
        ]


def _parse_vlan_stanza(
    lines: list[str],
    start: int,
    vlan_id: int,
    dhcp_vlans: set[int] | None = None,
    vrrp_body: _VrrpBody | None = None,
    clients: set[int] | None = None,
    stated: AddressLines | None = None,
) -> tuple[
    CanonicalVlan, list[CanonicalVRRPGroup], list[CanonicalIPv6Address], int
]:
    """Parse a ``vlan N`` stanza starting at *start* (body line).

    Returns the parsed :class:`CanonicalVlan`, the list of nested
    :class:`CanonicalVRRPGroup` instances (one per ``vrrp vrid N``
    sub-block), the list of SVI :class:`CanonicalIPv6Address` records
    (``ipv6 address`` inside the stanza — #10), and the index of the
    first line AFTER the stanza's outer ``exit``.

    VRRP groups and SVI IPv6 addresses parse here (rather than at the
    top level) because AOS-S nests them INSIDE the ``vlan N`` stanza —
    the VLAN is the SVI on this platform.  Both attach to the
    synthesised ``Vlan<N>`` :class:`CanonicalInterface` by the caller
    (the SVI-absorption path in :func:`parse_intent`); ``CanonicalVlan``
    itself is IPv4-only.

    Args:
        lines: The config's lines.
        start: The index of the stanza's first body line.
        vlan_id: The VLAN's id.
        dhcp_vlans: Given *vlan_id* if the stanza has a ``dhcp-server``
            line (the switch's DHCP server serves on the VLAN).
        vrrp_body: Given what each VRRP group's body states that the
            tree does not hold (:class:`_VrrpBody`); a group the body
            leaves disabled is then not among the groups returned.
        clients: Given *vlan_id* if the stanza has an ``ip address
            dhcp-bootp`` line (the VLAN's interface is a DHCP client).
        stated: Given what the VLAN's interface states of its addresses
            beside those returned, and the words behind each address
            (:class:`.._address_lines.AddressLines`).
    """
    if stated is None:
        stated = AddressLines()
    vlan = CanonicalVlan(id=vlan_id)
    # ``no untagged`` takes a port out of everything stated above it.
    # How long the list is when such a line is read is kept for the
    # port, and the entries above that mark leave the list once, when
    # the stanza ends: the list used to be written again whole for
    # every such line, which cost the square of the lines one VLAN
    # was given.
    untagged_gone: dict[str, int] = {}
    tagged_gone: dict[str, int] = {}
    vrrp_groups: list[CanonicalVRRPGroup] = []
    svi_ipv6: list[CanonicalIPv6Address] = []
    i = start
    while i < len(lines):
        tick()
        line = lines[i]
        stripped = line.strip()

        if not stripped or stripped.startswith(";"):
            i += 1
            continue
        # The stanza ends at its `exit` or an `end`, or at a line of
        # another context or of the top (`_ends_the_stanza`) -- not at
        # a line that has merely lost its indentation.
        if _leaves(stripped):
            i += 1
            break
        if _ends_the_stanza(line, stripped):
            break

        nm = _VLAN_NAME_RE.match(stripped)
        if nm:
            vlan.name = _unquote(nm.group(1))
            i += 1
            continue

        um = _UNTAGGED_RE.match(stripped)
        if um:
            if um.group(1):  # "no untagged ..." — strip ports
                for port in _parse_port_list(um.group(2)):
                    untagged_gone[port] = len(vlan.untagged_ports)
            else:
                vlan.untagged_ports.extend(_parse_port_list(um.group(2)))
            i += 1
            continue

        tm = _TAGGED_RE.match(stripped)
        if tm:
            if tm.group(1):  # "no tagged ..."
                for port in _parse_port_list(tm.group(2)):
                    tagged_gone[port] = len(vlan.tagged_ports)
            else:
                vlan.tagged_ports.extend(_parse_port_list(tm.group(2)))
            i += 1
            continue

        if clients is not None and _IP_ADDR_DHCP_RE.match(stripped):
            clients.add(vlan_id)
            i += 1
            continue

        # (#10) CanonicalVlan is IPv4-only, so -- exactly like VRRP
        # below -- an IPv6 address is collected here and the caller
        # attaches it to the synthesised ``Vlan<N>`` CanonicalInterface
        # (the canonical SVI home).
        if stated.line(f"Vlan{vlan_id}", stripped) or _on_an_address_line(
            f"Vlan{vlan_id}", stripped, vlan.ipv4_addresses, svi_ipv6, stated,
        ):
            i += 1
            continue

        # VRRP sub-block — `vrrp vrid N` opens a nested stanza
        # terminated by its own `exit`.  See _parse_vrrp_group_stanza
        # for the body grammar.  The group attaches to the synthesised
        # Vlan<N> CanonicalInterface (NOT to the CanonicalVlan itself)
        # in the caller, matching the cross-vendor canonical surface
        # which models VRRP as an interface property.
        vrid_m = _VRRP_VRID_HEADER_RE.match(stripped)
        if vrid_m:
            gid = int(vrid_m.group(1))
            where = f"vlan {vlan_id} vrrp vrid {gid}"
            group, next_i = _parse_vrrp_group_stanza(
                lines, i + 1, gid, vrrp_body, where,
            )
            if vrrp_body is None or not vrrp_body.left_out_here(where):
                vrrp_groups.append(group)
            i = next_i
            continue

        if dhcp_vlans is not None and _VLAN_DHCP_SERVER_RE.match(stripped):
            dhcp_vlans.add(vlan_id)

        i += 1
    if untagged_gone:
        vlan.untagged_ports = _stated_since(vlan.untagged_ports, untagged_gone)
    if tagged_gone:
        vlan.tagged_ports = _stated_since(vlan.tagged_ports, tagged_gone)
    return vlan, vrrp_groups, svi_ipv6, i


def _parse_vrrp_group_stanza(
    lines: list[str],
    start: int,
    gid: int,
    body: _VrrpBody | None = None,
    where: str = "",
) -> tuple[CanonicalVRRPGroup, int]:
    """Walk the body of ``vrrp vrid N`` until the inner ``exit``.

    Returns the parsed :class:`CanonicalVRRPGroup` and the index of
    the first line AFTER the sub-block's ``exit``.

    Body grammar (HPE's AOS-S 16.11 Multicast and Routing Guide):

      * ``owner``                   — VIP owner → ``priority = 255``
        (RFC 5798 address-owner priority; now representable)
      * ``backup``                  — explicit backup role (no field)
      * ``virtual-ip-address X``    — append to ``virtual_ips``, one
        line an address (legacy ``X <mask>`` two-token form tolerated;
        mask dropped)
      * ``priority N``              — integer 1-254
      * ``advertise-interval N``    — seconds, 1-40 (default 1)
      * ``[no] preempt-mode``       — "Enabled by default", so a group
        with no such line preempts
      * ``enable``                  — group is active (implicit on
                                       canonical; tracked but no field)

    Given *body*, what the stanza states that the tree does not hold
    is put there under *where* (``vlan <id> vrrp vrid <n>``): each
    other line by its command word, a group whose last ``enable`` or
    ``disable`` is ``disable`` (left out by the caller), and a group
    that states neither.  Up to 0.8.2 every such line was skipped
    with nothing said, and a disabled group was translated as running.
    """
    group = CanonicalVRRPGroup(group_id=gid, mode="vrrp", preempt=True)
    state = ""
    i = start
    while i < len(lines):
        tick()
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith(";"):
            i += 1
            continue
        # Inner ``exit`` closes the vrrp vrid sub-block.  ``end``
        # closes it and the VLAN's stanza too: it is left for the
        # VLAN's reader, which ends there.
        left = _leaves(stripped)
        if left or _ends_the_stanza(line, stripped):
            # ``exit`` closes the sub-block; ``end``, or a line of
            # another context or of the top (a paste without its
            # `exit`), ends it as well, and the VLAN's stanza then
            # meets the same line and ends there too.
            if body is not None:
                body.ended(where, state)
            return group, (i + 1 if left == "exit" else i)

        vip = _VRRP_VIRTUAL_IP_RE.match(stripped)
        if vip:
            group.virtual_ips.append(vip.group(1))
            i += 1
            continue

        pri = _VRRP_PRIORITY_RE.match(stripped)
        if pri:
            group.priority = int(pri.group(1))
            i += 1
            continue

        # ``owner`` declares this switch the VIP owner — VRRP reserves
        # priority 255 for the owner (RFC 5798 §6.1).  ``CanonicalVRRPGroup.
        # priority`` now spans the full 0-255 union, so ``owner`` maps to its
        # true value 255 (was clamped to 254 while 255 was unrepresentable);
        # render inverts it back to ``owner`` so the role round-trips.
        # ``backup`` is the complementary explicit role with no priority
        # implication — consume it (priority stays whatever ``priority N``
        # set, or the default).
        if stripped.lower() == "owner":
            group.priority = 255
            i += 1
            continue
        if stripped.lower() == "backup":
            i += 1
            continue

        preempt = _VRRP_PREEMPT_RE.match(stripped)
        if preempt:
            group.preempt = not preempt.group(1)
            i += 1
            continue

        interval = _VRRP_INTERVAL_RE.match(stripped)
        if interval and 1 <= int(interval.group(1)) <= 40:
            group.advertisement_interval = int(interval.group(1))
            i += 1
            continue

        if stripped.lower() in ("enable", "disable"):
            # There is no per-group ``enabled`` field: a group in the
            # tree runs, and the absence of a group from the tree IS
            # its disabled state.  The last of the two words decides,
            # and the caller leaves a disabled group out.
            state = stripped.lower()
            i += 1
            continue

        # Any other body line (a tracked port or VLAN, a preempt delay)
        # states something the tree does not hold: said, by its
        # command word, and not translated.
        if body is not None:
            body.unread(stripped, where)
        i += 1
    if body is not None:
        body.ended(where, state)
    return group, i


def _fresh_record(name: str) -> CanonicalInterface:
    """The record an ``interface`` stanza with no lines makes."""
    return CanonicalInterface(name=name, enabled=True, interface_type=_infer_iface_type(name))


def _on_an_address_line(
    name: str,
    stripped: str,
    ipv4: list[CanonicalIPv4Address],
    ipv6: list[CanonicalIPv6Address],
    stated: AddressLines,
    *,
    loopback: bool = False,
) -> bool:
    """Read *stripped*, a line of the stanza of *name*, as an address
    into *ipv4* or *ipv6*, and give *stated* the words behind it
    (:meth:`.._address_lines.AddressLines.read`).

    ``ipv6 address dhcp full`` states no address, and a length past 128
    is no address of any.  A loopback's address is given with no mask
    (:data:`_IP_ADDR_HOST_RE`): a host address, /32 or /128.

    An IPv6 address with a word that is not known (``anycast``) is left
    out: the word can say that the address is not the one that is
    written.

    Returns:
        Whether the line is an address.
    """
    for pattern in (_IP_ADDR_CIDR_RE, _IP_ADDR_MASK_RE, _IP_ADDR_HOST_RE if loopback else None):
        m = pattern.match(stripped) if pattern is not None else None
        if m is None:
            continue
        stated.read(name, " ".join(m.group(0).split()), stripped[m.end():], kept=True)
        if pattern is _IP_ADDR_CIDR_RE:
            length = int(m.group(2))
        elif pattern is _IP_ADDR_MASK_RE:
            length = _mask_to_prefix(m.group(2), vendor="aruba_aoss")
        else:
            length = 32
        ipv4.append(CanonicalIPv4Address(ip=m.group(1), prefix_length=length))
        return True

    m = _IPV6_ADDR_RE.match(stripped)
    if m is None:
        return False
    behind = stripped[m.end():].lower().split()
    link_local = "link-local" in behind
    # AOS-S states a link-local address with no length, which is always
    # 64 (HPE's IPv6 guides, 16.04 to 16.11).
    if m.group(2) is None and not (link_local or loopback):
        return False
    if not stated.read(
        name, " ".join(m.group(0).split()), " ".join(behind), held=("link-local",),
    ):
        return True
    if m.group(2) is not None:
        length = int(m.group(2))
    else:
        length = 64 if link_local else 128
    if length <= 128:
        ipv6.append(CanonicalIPv6Address(
            ip=m.group(1), prefix_length=length,
            scope="link-local" if link_local else "global",
        ))
    return True


def _parse_interface_stanza(
    lines: list[str],
    start: int,
    iface_name: str,
    into: CanonicalInterface | None = None,
    vlan_lines: list[re.Match[str]] | None = None,
    loopback: bool = False,
    stated: AddressLines | None = None,
) -> tuple[CanonicalInterface, int]:
    """Parse an ``interface X`` stanza starting at *start*.

    Args:
        lines: The config, cut into lines.
        start: Index of the first line after the stanza's header.
        iface_name: The interface the header names.
        into: The record an earlier stanza for the same interface
            made.  The lines of this one are read into it -- a later
            line replaces what an earlier one set, an address is
            added -- which is what the device does with two stanzas
            for one interface.
        vlan_lines: Where the stanza's ``[no] tagged vlan <list>`` and
            ``[no] untagged vlan <id>`` lines go, in the order they
            are met (:data:`_PORT_VLAN_LINE_RE`).  They change VLAN
            records, which the caller holds; the caller applies them
            once the stanza is read (:class:`_Memberships`).  ``None``
            reads them and keeps nothing.
        loopback: The stanza is a loopback's, whose addresses are given
            with no mask (:func:`_on_an_address_line`).
        stated: Given what the interface states of its addresses beside
            those of its record, and the words behind each address
            (:class:`.._address_lines.AddressLines`).

    Returns the parsed :class:`CanonicalInterface` and the index of
    the first line AFTER the stanza's ``exit``.
    """
    if stated is None:
        stated = AddressLines()
    iface = into if into is not None else _fresh_record(iface_name)
    i = start
    while i < len(lines):
        tick()
        line = lines[i]
        stripped = line.strip()

        if not stripped or stripped.startswith(";"):
            i += 1
            continue
        if _leaves(stripped):
            i += 1
            break
        if _ends_the_stanza(line, stripped):
            break

        nm = _IFACE_NAME_RE.match(stripped)
        if nm:
            iface.description = _unquote(nm.group(1))
            i += 1
            continue

        vlan_line = _PORT_VLAN_LINE_RE.match(stripped)
        if vlan_line:
            if vlan_lines is not None:
                vlan_lines.append(vlan_line)
            i += 1
            continue

        if stripped == "enable":
            iface.enabled = True
            i += 1
            continue

        if stripped == "disable":
            iface.enabled = False
            i += 1
            continue

        if stated.line(iface_name, stripped) or _on_an_address_line(
            iface_name, stripped, iface.ipv4_addresses, iface.ipv6_addresses, stated,
            loopback=loopback,
        ):
            i += 1
            continue

        # `routing` keyword toggles L3 mode — informational since we
        # infer from the presence of `ip address`.
        i += 1
    return iface, i


def _one_default(
    intent: CanonicalIntent, gateways: list[CanonicalStaticRoute], routing: bool,
) -> list[tuple[str, tuple[str, ...]]]:
    """Leave out the default the switch does not use, and say so.

    A switch that routes (``ip routing``) does not use its default
    gateway (:data:`_IP_ROUTING_RE`): each route an ``ip
    default-gateway`` line made is left out.  A switch that does not
    route uses its gateway: where it states one, each other route to
    the default is left out, since no HPE page found says whether
    such a switch uses it as well, and written for a target that
    routes the two would be two defaults.  A switch with no gateway
    keeps its routes as they are.

    Args:
        intent: The tree, its routes read; changed in place.
        gateways: The routes the ``ip default-gateway`` lines made.
        routing: Whether the config states ``ip routing``, and no
            later ``no ip routing``.

    Returns:
        ``(kind, path)`` for each route left out, as
        :func:`left_out_rows` takes them (the path names no
        address).
    """
    if not gateways:
        return []
    made = {id(route) for route in gateways}
    if routing:
        intent.static_routes = [
            route for route in ticked(intent.static_routes) if id(route) not in made
        ]
        return [("routing-gateway", ("ip", "default-gateway"))] * len(gateways)
    kept: list[CanonicalStaticRoute] = []
    left_out = 0
    for route in ticked(intent.static_routes):
        if route.destination == "0.0.0.0/0" and id(route) not in made:
            left_out += 1
        else:
            kept.append(route)
    intent.static_routes = kept
    return [("gateway-default", ("ip", "route", "0.0.0.0/0"))] * left_out


def _past_the_oobm_stanza(lines: list[str], start: int) -> int:
    """The index of the first line after the ``oobm`` stanza whose body
    starts at *start*.

    Nothing in the stanza is read: its lines configure the out-of-band
    management port, and several are lines the top of the config reads
    otherwise.  ``ip default-gateway`` there is the management port's
    gateway and not the switch's default route; ``ip address`` is the
    port's own address; ``interface enable`` turns the port on and
    enters no context.  The open context decides what such a line
    means, so none of them ends the stanza (:data:`_OOBM_WORDS_RE`),
    with its indentation or without.

    The stanza ends at its own ``exit`` -- a stack member's nested
    ``member N`` context has an ``exit`` of its own first -- or at an
    ``end``; or at a line in column 0 that is no word of the context
    and that enters another context or that the top of the config
    reads (:func:`_ends_the_stanza`).  So an ``oobm`` with no ``exit``
    keeps the management port's gateway, and loses no ``hostname``
    or ``vlan`` stanza after it.
    """
    depth = 0
    i = start
    while i < len(lines):
        tick()
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith(";"):
            i += 1
            continue
        left = _leaves(stripped)
        if left:
            i += 1
            if left == "end" or not depth:
                break
            depth -= 1
            continue
        if not _OOBM_WORDS_RE.match(stripped) and _ends_the_stanza(line, stripped):
            break
        if _MEMBER_BLOCK_RE.match(stripped):
            depth += 1
        i += 1
    return i


def _past_a_line_nothing_reads(lines: list[str], at: int) -> int:
    """The index of the first line after the line at *at*, which the
    walk of :func:`parse_intent` reads nothing of -- and, where that
    line enters a context the top of the config reads nothing of
    (``stacking``, ``vsf``, ``device-profile``, ``router``, an
    ``interface`` no header pattern takes: :data:`_OPENS_A_CONTEXT_RE`),
    after the context's body.

    The header's row says the context is not translated, and so says
    its lines.  A body that keeps its indentation is passed by the top
    of the config a line at a time, and nothing is done here: the index
    returned is the next line's.  A body in column 0 -- a text without its
    indentation -- ends where the device ends it: at its own ``exit``
    (a ``member N`` context nested in it has an ``exit`` of its own
    first) or at an ``end``, or at a line in column 0 that enters
    another context or that the top of the config reads
    (:func:`_ends_the_stanza`), which is read again there.  So such a
    text has the rows of the text it was.  A context with no ``exit``
    takes, in such a text, the lines in column 0 after it up to one of
    those, as a ``vlan`` stanza does; and the body of a context this
    parser does not know as one (``openflow``'s, say) is read at the
    top of such a text, and has rows of its own.
    """
    start = at + 1
    if not _OPENS_A_CONTEXT_RE.match(lines[at].strip()):
        return start
    first = start
    while first < len(lines):
        tick()
        stripped = lines[first].strip()
        if stripped and not stripped.startswith(";"):
            break
        first += 1
    if first >= len(lines) or lines[first][0].isspace():
        return start
    depth = 0
    i = first
    while i < len(lines):
        tick()
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith(";"):
            i += 1
            continue
        left = _leaves(stripped)
        if left:
            i += 1
            if left == "end" or not depth:
                break
            depth -= 1
            continue
        if _ends_the_stanza(line, stripped):
            break
        if _MEMBER_BLOCK_RE.match(stripped):
            depth += 1
        i += 1
    return i


# ---------------------------------------------------------------------------
# The switch's own DHCP server
# ---------------------------------------------------------------------------
#
# HPE, ArubaOS-Switch Management and Configuration Guide ("DHCPv4
# server"): ``dhcp-server pool <POOL-NAME>`` configures a pool "with
# either a static IP or a network IP range"; ``dhcp-server enable``
# enables the server in the switch, which "Defaults to disabled";
# "Range is configured to enable pool".  HPE's DHCP white paper: a pool
# is valid only as a dynamic pool ("a network address, subnet mask and
# IP range(s)") or a static pool ("a static IP-to-MAC binding"), and
# "The DHCP server will discard the invalid and incomplete pools".  Its
# examples enable the server on a VLAN with ``dhcp-server`` in the
# VLAN's stanza, and serve pools whose network is no VLAN of the
# switch to clients a relay forwards to it.  The switch refuses to
# change the server's configuration while it is enabled, so a printout
# has ``dhcp-server enable`` after its pools.

#: ``network <address>/<length>`` (HPE's syntax) or ``network <address>
#: <mask>`` (as the switch prints it).
_POOL_NETWORK_RE = re.compile(
    r"^network[ \t]+(\d{1,3}(?:\.\d{1,3}){3})(?:/(\d{1,2})|[ \t]+(\d{1,3}(?:\.\d{1,3}){3}))$", re.IGNORECASE,
)
#: ``range <low> [<high>]``.
_POOL_RANGE_RE = re.compile(
    r"^range[ \t]+(\d{1,3}(?:\.\d{1,3}){3})(?:[ \t]+(\d{1,3}(?:\.\d{1,3}){3}))?$", re.IGNORECASE,
)
#: ``default-router`` / ``dns-server``: up to eight addresses, printed in
#: quotes and separated by commas.
_POOL_ADDRESSES_RE = re.compile(r"^(?:default-router|dns-server)[ \t]+(\S.*)$", re.IGNORECASE)
#: ``lease [DD:HH:MM | infinite]``; HPE: "The default lease period is
#: one day".
_POOL_LEASE_RE = re.compile(
    r"^lease[ \t]+(?:(\d{1,5}):(\d{1,2}):(\d{1,2})|infinite)$", re.IGNORECASE,
)
_POOL_DOMAIN_RE = re.compile(r"^domain-name[ \t]+(\S.*)$", re.IGNORECASE)

#: The statements of a pool, in HPE's syntax, that the tree has no
#: place for.  Each is said by its word alone: an ``option`` holds what
#: a vendor's client is given, a key among it often enough.
_POOL_WORDS_NOT_READ = frozenset({
    "authoritative", "bootfile-name", "netbios-name-server", "netbios-node-type",
    "option", "tftp-server",
})

#: What a row of each kind (:func:`_pool_row`) says it stands for.  A
#: kind of ``""`` is a line of a pool in a form the parser does not read
#: (a ``no`` line among them).
_POOL_KINDS = {
    "": "a line in a form this parser does not read",
    "default-router": "a default router after the pool's first",
    "static-bind": "a static binding of an address to a MAC address",
}

#: Lease time HPE calls ``infinite``: DHCP's own "infinity" (RFC 2131),
#: as the IOS-XE CLI parser writes it.
_INFINITE_LEASE = 0xFFFFFFFF


@dataclass
class _Pool:
    """What a ``dhcp-server pool`` states, from every stanza of its name
    (a context entered again is the same pool)."""

    name: str
    network: str = ""
    #: Each ``range`` line's first and last address, as integers.
    ranges: list[tuple[int, int]] = field(default_factory=list)
    routers: list[str] = field(default_factory=list)
    dns_servers: list[str] = field(default_factory=list)
    lease_time: int = 86400
    domain_name: str = ""
    static_binds: int = 0
    #: The kinds of statement not read, in the order they were met.
    unread: dict[str, None] = field(default_factory=dict)


def _addresses(text: str) -> list[str]:
    """The IPv4 addresses of a ``default-router`` or ``dns-server`` line,
    quoted and separated by commas as the switch prints them, or by
    spaces as they are typed; none if one of them is no address."""
    found: list[str] = []
    for word in ticked(_unquote(text).replace(",", " ").split()):
        try:
            found.append(str(ipaddress.IPv4Address(word)))
        except ValueError:
            return []
    return found


def _read_pool_statement(pool: _Pool, statement: str) -> None:
    """Read *statement*, a line of *pool*'s context without its white
    space, into *pool*.  A statement the tree has no place for, or in a
    form this parser does not read, is noted by its kind and nothing of
    its value."""
    word = statement.split(None, 1)[0].lower()
    if word == "network":
        found = _POOL_NETWORK_RE.match(statement)
        if found:
            try:
                pool.network = str(ipaddress.IPv4Network(
                    f"{found.group(1)}/{found.group(2) or found.group(3)}", strict=False,
                ))
                return
            except ValueError:
                pass
    elif word == "range":
        found = _POOL_RANGE_RE.match(statement)
        if found:
            try:
                low = int(ipaddress.IPv4Address(found.group(1)))
                high = int(ipaddress.IPv4Address(found.group(2) or found.group(1)))
            except ValueError:
                pass
            else:
                # A range whose first address is above its last says
                # nothing of what the pool hands out.
                if low <= high:
                    pool.ranges.append((low, high))
                    return
    elif word in ("default-router", "dns-server"):
        found = _POOL_ADDRESSES_RE.match(statement)
        addresses = _addresses(found.group(1)) if found else []
        if addresses:
            if word == "default-router":
                pool.routers = addresses
            else:
                pool.dns_servers = addresses
            return
    elif word == "lease":
        found = _POOL_LEASE_RE.match(statement)
        if found:
            days, hours, minutes = found.group(1, 2, 3)
            pool.lease_time = (
                _INFINITE_LEASE if days is None
                else int(days) * 86400 + int(hours) * 3600 + int(minutes) * 60
            )
            return
    elif word == "domain-name":
        found = _POOL_DOMAIN_RE.match(statement)
        if found:
            pool.domain_name = _unquote(found.group(1))
            return
    elif word == "static-bind":
        pool.static_binds += 1
        return
    elif word in _POOL_WORDS_NOT_READ:
        pool.unread.setdefault(word, None)
        return
    pool.unread.setdefault("", None)


def _parse_dhcp_pool_stanza(lines: list[str], start: int, pool: _Pool) -> int:
    """Read the body of a ``dhcp-server pool`` stanza, which starts at
    *start*, into *pool*; the index of the first line after it.  The
    stanza ends as every stanza ends (:func:`_ends_the_stanza`)."""
    i = start
    while i < len(lines):
        tick()
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith(";"):
            i += 1
            continue
        if _leaves(stripped):
            i += 1
            break
        if _ends_the_stanza(line, stripped):
            break
        _read_pool_statement(pool, stripped)
        i += 1
    return i


def _pool_row(kind: str, names: list[str]) -> str:
    """The row for the statements of a kind that the pools *names* hold
    and the tree has no place for."""
    head = f"dhcp-server pool {kind}" if kind else "dhcp-server pool"
    what = _POOL_KINDS.get(kind, "a statement of a DHCP pool")
    pools = "pool" if len(names) == 1 else "pools"
    return f"{head} (in {pools} {a_few_named(names)}: {what}; not translated)"


class _DhcpServer:
    """The switch's DHCP server, as the lines of a config state it.

    What is in force is known only once the last line has been read
    (``dhcp-server enable`` comes after the pools), so the lines are
    kept and :meth:`finish` makes the tree's pools and the rows.
    """

    def __init__(self) -> None:
        self.enabled = False
        self.pools: dict[str, _Pool] = {}
        #: The VLANs whose stanza states ``dhcp-server``.
        self.vlans: set[int] = set()
        #: The first words of each line that sets something of the
        #: server, as it begins (``no dhcp-server ping``): no value.
        self._settings: list[list[str]] = []

    def pool(self, name: str) -> _Pool:
        """The pool of *name*, made the first time it is named."""
        found = self.pools.get(name)
        if found is None:
            found = self.pools[name] = _Pool(name)
        return found

    def server_line(self, no: bool, word: str, rest: str) -> None:
        """A line of the top that begins ``dhcp-server`` and *word*.
        ``enable`` and ``disable`` (or ``no`` before either) turn the
        server on and off, and the last such line is the switch's."""
        lowered = word.lower()
        if lowered in ("enable", "disable") and not rest.strip():
            self.enabled = (lowered == "enable") != no
        else:
            self._settings.append([*(["no"] if no else []), "dhcp-server", _shown(lowered)])

    def finish(
        self, vlans: Iterable[CanonicalVlan], say: Callable[[str], None],
    ) -> tuple[list[CanonicalDHCPPool], list[tuple[str, list[str]]]]:
        """The pools of the tree, and the statements left out because
        they are not in force (for :func:`left_out_rows`).  What is in
        force and has no place in the tree is given to *say*: one row
        a kind, which names a few pools."""
        left_out: list[tuple[str, list[str]]] = []
        if not self.enabled:
            for pool in ticked(self.pools.values()):
                left_out.append(("disabled", ["dhcp-server", "pool", _shown(pool.name)]))
            for setting in ticked(self._settings):
                left_out.append(("disabled", setting))
            return [], left_out
        for setting in ticked(self._settings):
            say(f"{' '.join(setting)} (a setting of the DHCP server; not translated)")
        served = self._served(vlans)
        pools: list[CanonicalDHCPPool] = []
        unread: dict[str, list[str]] = {}
        for pool in ticked(self.pools.values()):
            kinds = list(pool.unread)
            if pool.network and pool.ranges:
                pools.append(self._record(pool, served))
                if len(pool.routers) > 1:
                    kinds.append("default-router")
                if pool.static_binds:
                    kinds.append("static-bind")
            elif pool.static_binds:
                # A static pool: a binding the tree has no place for.
                kinds = ["static-bind"]
            else:
                left_out.append(("incomplete", ["dhcp-server", "pool", _shown(pool.name)]))
                continue
            for kind in kinds:
                unread.setdefault(kind, []).append(f'"{_shown(pool.name)}"')
        for kind, names in unread.items():
            say(_pool_row(kind, names))
        return pools, left_out

    def _served(self, vlans: Iterable[CanonicalVlan]) -> dict[ipaddress.IPv4Network, int]:
        """The subnet of each address of a VLAN the server serves on,
        and the VLAN (the first, of two with one subnet)."""
        served: dict[ipaddress.IPv4Network, int] = {}
        for vlan in ticked(vlans):
            if vlan.id not in self.vlans:
                continue
            for address in vlan.ipv4_addresses:
                try:
                    subnet = ipaddress.IPv4Network(f"{address.ip}/{address.prefix_length}", strict=False)
                except ValueError:
                    continue
                served.setdefault(subnet, vlan.id)
        return served

    @staticmethod
    def _record(pool: _Pool, served: dict[ipaddress.IPv4Network, int]) -> CanonicalDHCPPool:
        """The tree's pool for a dynamic *pool*: every address its
        ranges hand out -- the largest run, the first of two as large,
        as its range and the others beside it in address order, ranges
        that meet or overlap made one -- and its first default router
        (the rest are said), on the ``Vlan<N>`` whose subnet the pool's
        network is."""
        vlan_id = served.get(ipaddress.IPv4Network(pool.network))
        runs: list[tuple[int, int]] = []
        for low, high in ticked(sorted(pool.ranges)):
            if runs and low <= runs[-1][1] + 1:
                if high > runs[-1][1]:
                    runs[-1] = (runs[-1][0], high)
            else:
                runs.append((low, high))
        kept = max(runs, key=lambda run: (run[1] - run[0], -run[0]))
        return CanonicalDHCPPool(
            interface=f"Vlan{vlan_id}" if vlan_id is not None else "",
            network=pool.network,
            start_ip=as_text(kept[0]),
            end_ip=as_text(kept[1]),
            more_ranges=[
                CanonicalDHCPRange(start_ip=as_text(low), end_ip=as_text(high))
                for low, high in ticked(runs) if (low, high) != kept
            ],
            gateway=pool.routers[0] if pool.routers else "",
            dns_servers=list(pool.dns_servers),
            lease_time=pool.lease_time,
            domain_name=pool.domain_name,
        )


#: The most rows :class:`_Memberships` gives for the lines it left out.
#: Every row is in every answer, and a config is whatever was pasted.
_ROWS_SHOWN = 50
#: The most VLAN ids, and the most characters of a line, one row spells
#: out: a line names thousands of ids in a few bytes, and as many ports
#: as it likes.
_IDS_SHOWN = 8
_LINE_SHOWN = 120
#: The most port names one row spells out.
_PORTS_SHOWN = 4


def _route_destination(dest: str, mask: str | None) -> str:
    """A route's destination as CIDR.  *mask* is the OPTIONAL
    dotted-decimal mask (legacy Aruba form): when present it gives the
    prefix length; when absent *dest* was already CIDR (or a bare IP,
    defaulting to /32)."""
    if mask is None:
        return _dest_to_cidr(dest)
    try:
        prefix = _mask_to_prefix(mask, vendor="aruba_aoss")
    except ParseError:
        # Non-contiguous mask — unusual; fall back to /32 host-route
        # semantic so render still produces something parseable.
        prefix = 32
    return f"{dest}/{prefix}"


def _shown(line: str) -> str:
    """*line*, or its first :data:`_LINE_SHOWN` characters and a mark
    that it was cut."""
    return line if len(line) <= _LINE_SHOWN else line[: _LINE_SHOWN - 1] + "\u2026"


def _few_ids(ids: list[int]) -> str:
    """*ids*, sorted and distinct, as an id list: its first
    :data:`_IDS_SHOWN` runs, and how many ids are not shown."""
    runs = _coalesce_vlan_ids(ids).split(",")
    if len(runs) <= _IDS_SHOWN:
        return ",".join(runs)
    in_shown = 0
    for run in runs[:_IDS_SHOWN]:
        low, _, high = run.partition("-")
        in_shown += int(high) - int(low) + 1 if high else 1
    return f"{','.join(runs[:_IDS_SHOWN])} and {len(ids) - in_shown} more"


def _few_ports(ports: list[str]) -> str:
    """*ports*, distinct, as a row spells them: the first
    :data:`_PORTS_SHOWN`, each cut as a line is, and how many are not
    shown."""
    shown = ",".join(_shown(port) for port in ports[:_PORTS_SHOWN])
    word = "port" if len(ports) == 1 else "ports"
    rest = len(ports) - _PORTS_SHOWN
    return f"{word} {shown}" + (f" and {rest} more" if rest > 0 else "")


def _cut(cuts: dict[int, tuple[CanonicalVlan, dict[str, int]]], vlan: CanonicalVlan, port: str, at: int) -> None:
    """Note that *port* leaves *vlan*'s list once the config has been
    read: every entry of it above *at*, the length the list had when
    the line that took it out was read.  An entry a later line puts
    there is kept."""
    cuts.setdefault(id(vlan), (vlan, {}))[1][port] = at


class _Memberships:
    """Which VLAN a port is untagged in, and what later lines take out
    of a VLAN's lists, while a config is read.

    Two kinds of line state a port's part in a VLAN: the VLAN's own
    (``vlan 20`` / ``untagged 4``) and the port's (``interface 4`` /
    ``untagged vlan 20``, or ``interface 4 untagged vlan 20`` on one
    line).  Both set the same thing, and the later line wins whichever
    kind it is.  A port is untagged in one VLAN at a time, so a line
    that makes it untagged in another takes it out of the one it was in
    (HPE's own example: a port made untagged in VLAN 10 is printed
    ``no untagged`` under VLAN 1).

    What a line takes out of a VLAN's list leaves the list after the
    last line (:meth:`finish`): until then nothing reads an earlier
    VLAN's list, and a list written again for every such line cost the
    square of the lines.  What leaves is what the list held when the
    line was read, so a later line that puts the port back is kept --
    a port moved out of VLAN 1 and then back into it is in VLAN 1, not
    in no VLAN at all.

    A port's line applies to the VLAN as the config has declared it
    by then (the record of the last ``vlan N`` stanza above it).  A
    line that names a VLAN no stanza above it declares makes no VLAN:
    it is left out, and said in a row of ``dropped_tier3_sections``
    (:meth:`rows`).  On the switch the one-line form is refused for a
    VLAN that does not exist; what it does with the form inside an
    ``interface`` stanza is not established.  The same rows say what
    else a line was left out for (:meth:`say`).
    """

    def __init__(self, intent: CanonicalIntent) -> None:
        self._vlan = GrowingIndex(lambda: intent.vlans, lambda vlan: vlan.id, last=True)
        self._untagged_in: dict[str, CanonicalVlan] = {}
        self._untagged_out: dict[int, tuple[CanonicalVlan, dict[str, int]]] = {}
        self._tagged_out: dict[int, tuple[CanonicalVlan, dict[str, int]]] = {}
        self._left_out: dict[str, int] = {}
        #: Those of the rows that hold the job.
        self._holding: set[str] = set()
        self._not_listed = 0
        self._not_listed_holds = False
        #: The ports :meth:`one_participation` took out of a VLAN's
        #: two lists: named by the config, and given a record all the
        #: same (:func:`_a_record_for_every_port_named`).
        self.not_chosen: set[str] = set()

    def _untagged(self, port: str, vlan: CanonicalVlan) -> None:
        holder = self._untagged_in.get(port)
        if holder is not None and holder is not vlan:
            _cut(self._untagged_out, holder, port, len(holder.untagged_ports))
        self._untagged_in[port] = vlan

    def vlan_read(self, vlan: CanonicalVlan) -> None:
        """A ``vlan`` stanza has been read into *vlan*: each port it
        lists untagged leaves the VLAN it was untagged in before."""
        for port in dict.fromkeys(vlan.untagged_ports):
            self._untagged(port, vlan)

    def port_line(
        self, ports: list[str], no: str | None, kind: str, ids: str, line: str, *, counted: bool,
    ) -> None:
        """Apply one of a port's lines: ``[no] tagged vlan <ids>`` or
        ``[no] untagged vlan <ids>`` for each of *ports*.

        What the line makes (or, with ``no``, notes for removal) is one
        entry a port a VLAN, and it is counted before the first is
        made.

        Args:
            ports: The ports, as the tree names them.
            no: The line's ``no``, if it has one.
            kind: ``tagged`` or ``untagged``.
            ids: The VLAN id list as the line writes it.
            line: The line in the vendor's one-line form (``[no]
                interface 4 untagged vlan 20``), for a row.
            counted: Whether *ports* were made from this very line --
                the one-line form, whose port ranges were counted as
                they were made, for one VLAN.  In a stanza they were
                made once, for its header, and every line of it
                stamps all of them again.
        """
        found: list[CanonicalVlan] = []
        absent: list[int] = []
        for vid in dict.fromkeys(_parse_vlan_list(ids)):
            vlan = self._vlan.get(vid)
            if vlan is None:
                absent.append(vid)
            else:
                found.append(vlan)
        if absent:
            self._say(line, absent)
        stamps = len(ports) * (len(found) - 1 if counted else len(found))
        if stamps > 0:
            charge("memberships", stamps, line)
        tagged = kind.lower() == "tagged"
        for vlan in found:
            for port in ports:
                if no and tagged:
                    _cut(self._tagged_out, vlan, port, len(vlan.tagged_ports))
                elif no:
                    _cut(self._untagged_out, vlan, port, len(vlan.untagged_ports))
                    if self._untagged_in.get(port) is vlan:
                        del self._untagged_in[port]
                elif tagged:
                    vlan.tagged_ports.append(port)
                else:
                    vlan.untagged_ports.append(port)
                    self._untagged(port, vlan)

    def _say(self, line: str, absent: list[int]) -> None:
        self.say(
            f"{_shown(line)} ({'VLAN' if len(absent) == 1 else 'VLANs'} {_few_ids(sorted(absent))}: "
            f"declared by no vlan stanza above the line; not translated)"
        )

    def say(self, row: str, *, holds: bool = False) -> None:
        """Keep *row*, which ends in a closing bracket, for a line that
        was left out: one row for the lines that read alike, and no
        more than :data:`_ROWS_SHOWN` rows.  *holds* says that the row
        holds the job, and so does the last row where it counts such a
        line."""
        if row in self._left_out:
            self._left_out[row] += 1
        elif len(self._left_out) < _ROWS_SHOWN:
            self._left_out[row] = 1
            if holds:
                self._holding.add(row)
        else:
            self._not_listed += 1
            self._not_listed_holds |= holds

    def finish(self) -> None:
        """Take out of each VLAN's lists what later lines took out."""
        for vlan, gone in self._untagged_out.values():
            vlan.untagged_ports = _stated_since(vlan.untagged_ports, gone)
        for vlan, gone in self._tagged_out.values():
            vlan.tagged_ports = _stated_since(vlan.tagged_ports, gone)

    def one_participation(self, vlans: list[CanonicalVlan]) -> None:
        """Leave out a port that a VLAN lists both tagged and untagged,
        and say it.

        HPE gives a port one participation in each VLAN (tagged,
        untagged, no or forbid), so the switch holds one of the two,
        and the parser does not read which: whether a later line
        replaces the earlier one is not established, and a VLAN
        stanza's lines and a port's lines can state the two in either
        order.  Kept, both reached every target: on one whose trunk
        list holds its native VLAN, a VLAN the switch may carry tagged
        was carried untagged.  So neither membership is translated,
        and a row names the VLAN and the first few ports.  The port
        is still the config's, and keeps its record (:attr:`not_chosen`).
        Run after :meth:`finish`: a membership a later ``no`` line took
        out is not one of the two.
        """
        for vlan in ticked(vlans):
            if not vlan.tagged_ports or not vlan.untagged_ports:
                continue
            both = set(vlan.tagged_ports).intersection(vlan.untagged_ports)
            if not both:
                continue
            named = [port for port in dict.fromkeys(vlan.untagged_ports) if port in both]
            self.not_chosen.update(both)
            vlan.tagged_ports = [port for port in vlan.tagged_ports if port not in both]
            vlan.untagged_ports = [port for port in vlan.untagged_ports if port not in both]
            self.say(
                f"vlan {vlan.id} ({_few_ports(named)}: listed tagged and untagged, where a "
                f"port has one of the two in a VLAN and which one is not read; not translated)"
            )

    def rows(self) -> list[str]:
        """The rows for the lines that were left out (a line that named
        a VLAN no stanza declared, what a context for several ports
        set): lines that read alike share one, and past
        :data:`_ROWS_SHOWN` one last row counts the rest."""
        rows = []
        for row, count in self._left_out.items():
            said = row if count == 1 else f"{row[:-1]}; {count} lines)"
            rows.append(row_that_holds_the_job(said) if row in self._holding else said)
        if self._not_listed:
            said = (
                f"{self._not_listed} more lines left out as the rows above say "
                f"(not translated; not listed)"
            )
            rows.append(row_that_holds_the_job(said) if self._not_listed_holds else said)
        return rows


# ---------------------------------------------------------------------------
# What a written line gives back
# ---------------------------------------------------------------------------
#
# For the renderer.  It leaves a port's ``interface`` stanza out only
# where another line of its output gives the port back, and whether a
# line does is this parser's to say: it is asked here, with the
# patterns and the readers the parse itself uses, of the text as it
# is written -- not answered from what a name looks like.


def _members_read_from(line: str) -> list[str]:
    """The LAG members this parser reads from *line*: those of a
    ``trunk`` line that stands as the top-level loop takes one (one
    line, from column 0), under the names the tree would have for
    them.  None from anything else.

    A member list with a space in it is no ``trunk`` line to
    :data:`_TRUNK_LINE_RE`: such a line gives back none of its ports.
    """
    if line.splitlines() != [line] or line[0].isspace():
        return []
    trunk = _TRUNK_LINE_RE.match(line.strip())
    lag = _build_lag_from_trunk_line(trunk) if trunk else None
    return [] if lag is None else list(lag.members)


def _lists_read_from(stanza: str) -> tuple[list[str], list[str]]:
    """The untagged and the tagged ports this parser reads from a
    ``vlan`` stanza, given as the text of its header and of the lines
    under it: what :func:`_parse_vlan_stanza` makes of them.  Two
    empty lists where the text does not open with a header.

    The stanza and not the one line, because a list is read only
    while its stanza lasts, and the stanza ends where
    :func:`_ends_the_stanza` says.  A line break in a VLAN's name puts
    the rest of the name in column 0; that line is the stanza's unless
    it is a line of another context or of the top, and only then does
    nobody read the lists below it.
    """
    lines = stanza.splitlines()
    if not lines or lines[0][:1].isspace():
        return [], []
    header = _VLAN_HEADER_RE.match(lines[0].strip())
    if header is None:
        return [], []
    vlan = _parse_vlan_stanza(lines, 1, int(header.group(1)))[0]
    return vlan.untagged_ports, vlan.tagged_ports


# ---------------------------------------------------------------------------
# Text that is no line of the config
# ---------------------------------------------------------------------------

#: ``banner motd`` in column 0, and what opens its text.  ``show
#: running-config`` prints a banner as a quoted string that starts on
#: this line, right after the quote, and runs across lines, the text's
#: own line breaks printed as line breaks (HPE's K.11.00 figure; HPE's
#: 16.06 and 16.10 listing prints the escapes ``\'``, ``\n`` and ``\t``
#: as they were typed); the delimiter the operator typed is not
#: printed.  ``banner exec`` is read the same way, though no HPE page
#: shows it (inferred).  The match ends where the quote, or the typed
#: delimiter, begins.  ``banner motd`` with nothing after it opens
#: nothing, nor does ``no banner motd``.
_OPENS_A_BANNER_RE = re.compile(r"^banner[ \t]+(?:motd|exec)[ \t]+(?=[^ \t])", re.IGNORECASE)
#: A backslash and the character after it: an escape, which holds no
#: quote that ends a string.
_ESCAPE_RE = re.compile(r"\\.")

#: Said of a banner that is still open at the end of the text.  Each
#: sentence quotes nothing of the text, and names no delimiter: the
#: delimiter is the operator's.
UNENDED_BODY_MESSAGE = (
    "aruba_aoss: line {line} opens a banner that runs to the end of "
    "this text: `show running-config` prints a banner's text between "
    "two double quotes (one with a backslash in front of it is the "
    "text's own), and a banner typed with another delimiter ends at "
    "the next occurrence of it; this one has no end.  Read as it "
    "stands, every line after line {line} is the banner's text, and no "
    "line of it is configuration.  Paste the output of `show "
    "running-config` whole."
)
#: Said of a printed banner whose closing quote has text after it.
TEXT_AFTER_THE_END_MESSAGE = (
    "aruba_aoss: line {line} ends a banner, and has text after the "
    "double quote that ends it.  `show running-config` prints nothing "
    "there: a double quote in the banner's text ended it early, or the "
    "listing lost a line, so where the banner really ends cannot be "
    "told.  Paste the output of `show running-config` whole."
)
#: Said of a line outside every banner with an odd number of quotes,
#: after a printed banner.
ORPHAN_MESSAGE = (
    "aruba_aoss: line {line} is outside every banner, and holds an odd "
    "number of double quotes, counting none that a backslash escapes: "
    "the text of the banner that line {opened} opens holds a double "
    "quote too, and so ended before its end, and where it really ends, "
    "and where the configuration goes on, cannot be told.  Change the "
    "banner on the switch so that its text holds no double quote, or "
    "remove the banner's lines from the text you paste."
)


def _closing_quote(text: str, start: int) -> int:
    """Where the first double quote in *text* at or after *start* is that
    no backslash escapes, or -1.  A backslash takes the next character
    with it (HPE's escapes: ``\\"``, ``\\\\``, ``\\n``, ...), the line
    end included when it is the last character."""
    at = start
    quote = text.find('"', at)
    while quote >= 0:
        backslash = text.find("\\", at, quote)
        if backslash < 0:
            return quote
        at = backslash + 2
        if at > quote:
            # That quote was the backslash's: look past it.
            quote = text.find('"', at)
    return -1


def _ends_at_a_quote(text: str, number: int, start: int = 0) -> bool:
    """Whether the quoted banner text ends on *text* (from *start*): at
    a double quote no backslash escapes.  A line with text after that
    quote is refused (:data:`TEXT_AFTER_THE_END_MESSAGE`)."""
    at = _closing_quote(text, start)
    if at < 0:
        return False
    if text[at + 1:].strip():
        raise ParseError(
            TEXT_AFTER_THE_END_MESSAGE.format(line=number),
            path=f"line {number}", snippet="",
        )
    return True


def _quotes_in(text: str) -> int:
    """How many double quotes *text* holds once each backslash and the
    character after it are taken out."""
    if "\\" in text:
        text = _ESCAPE_RE.sub("", text)
    return text.count('"')


def _openers() -> Callable[[str, int], Body | None]:
    """The ``opens`` of one pass (:func:`without_banner_bodies`).

    It remembers the line of the last printed (quoted) banner, and
    refuses a later line outside every banner that holds an odd number
    of double quotes (:data:`ORPHAN_MESSAGE`): a stored text that holds
    a quote at the end of a line ends there, early, and the quote the
    switch printed after the text is left behind.  Not seen so: a
    stored text whose part after that quote holds an odd number of
    quotes on its last line (the printed quote makes it even), or opens
    another banner, which then takes that quote for its end.
    """
    quoted_at = 0

    def opens(text: str, number: int) -> Body | None:
        nonlocal quoted_at
        match = _OPENS_A_BANNER_RE.match(text)
        if match is None:
            if quoted_at and '"' in text and _quotes_in(text) % 2:
                raise ParseError(
                    ORPHAN_MESSAGE.format(line=number, opened=quoted_at),
                    path=f"line {number}", snippet="",
                )
            return None
        start = match.end()
        if text[start] == '"':
            # The printed form: the text starts after the quote, on this
            # line, and may end on it (``banner motd "Authorized use
            # only."``).
            quoted_at = number
            return Body(_ends_at_a_quote, ended=_ends_at_a_quote(text, number, start + 1))
        # The typed form, in a pasted script (``banner motd %``): the
        # text ends at the next occurrence of the delimiter, on this
        # line or a later one, and what follows it on its line is
        # discarded.
        delimiter = text[start]
        return Body(ends_anywhere(delimiter), ended=delimiter in text[start + 1:])

    return opens


def without_banner_bodies(raw: str) -> str:
    """*raw* with every line of each banner made empty, keeping its
    number (:func:`.._scanner.without_text_bodies`).

    A printed banner (:data:`_OPENS_A_BANNER_RE` and a double quote)
    ends at the first double quote that no backslash escapes: on the
    line that opens it, at the end of a line of its text, or alone on a
    line.  The lines between are text, whatever they hold.  A banner
    typed with another delimiter ends at the next occurrence of it,
    anywhere (:func:`.._scanner.ends_anywhere`).

    Raises:
        ParseError: A banner has no end before the end of the text; a
            printed one has text after its closing quote; a line of one
            ends in another character than a line feed; or a line
            outside every banner, after a printed one, holds an odd
            number of double quotes (:data:`ORPHAN_MESSAGE`).  Each
            message names the line and quotes nothing of the text.
    """
    return without_text_bodies(raw, _openers(), UNENDED_BODY_MESSAGE, codec="aruba_aoss")


# ---------------------------------------------------------------------------
# Lines in column 0 that nothing translates
# ---------------------------------------------------------------------------

#: The line ``show running-config`` prints above an AOS-S config
#: (``Running configuration:``), which is no line of it.
_PRINTOUT_HEADER_RE = re.compile(r"running[ \t]+configuration:[ \t]*\Z", re.IGNORECASE)

#: Words of a session, not of the configuration: a pasted ``configure
#: terminal``, ``end``, ``exit`` or ``write memory`` holds nothing to
#: translate.
_SESSION_WORDS = frozenset({"configure", "end", "exit", "write"})

#: The words AOS-S configurations begin a line in column 0 with, which
#: a row may show: the words the committed AOS-S inputs begin such a
#: line with (and take back with ``no``), the words of the public
#: AOS-S configurations on GitHub that more than one of them begins
#: such a line with, and the words this module's readers and the
#: AOS-S Tier-3 patterns read (``ipv6``, ``access-list``, ``vsf``).
#: ``encrypt-credentials`` is here for the row it makes: under that
#: setting a switch prints its accounts as ``encrypted-password``
#: lines, under a key the switch that loads them has to hold too.
#: A line that begins with another word is said all the same, in a
#: row that counts such lines and shows none of their text
#: (:func:`_rows_for_what_no_reader_takes`).  A word missing here
#: costs a row its name, never the row.
_COMMAND_WORDS = frozenset({
    "aaa", "access-list", "activate", "allow-unsupported-transceiver",
    "autorun", "cwmp", "device-profile", "dhcp", "dhcp-server",
    "dhcp-snooping", "encrypt-credentials", "hostname",
    "include-credentials", "interface",
    "ip", "ipv6", "lldp", "logging", "mac-delimiter", "management-vlan",
    "module", "ntp", "oobm", "openflow", "password",
    "power-over-ethernet", "primary-vlan", "qos", "radius-server",
    "router", "snmp-server", "snmpv3", "sntp", "spanning-tree",
    "stacking", "tacacs-server", "telnet-server", "tftp", "time", "timesync", "trunk",
    "vlan", "vsf", "web-management",
})

#: The words of :data:`_COMMAND_WORDS` whose second word says which of
#: their commands a line is (``aaa port-access``, ``ip ssh``,
#: ``snmp-server enable``, ``spanning-tree mode``).  After any other
#: the second word is often a value (``vlan 10``, ``trunk 1-2``,
#: ``module 1``, ``primary-vlan 10``), which a row does not show
#: (``_tier3_detection.command_label``).  ``logging`` is not one:
#: the word after it is the syslog server, and HPE's AOS-S pages do
#: not say that it cannot be a host name; and ``password`` is not
#: one either, since a row is cut after it.
_FAMILIES = frozenset({
    "aaa", "activate", "cwmp", "device-profile", "dhcp", "dhcp-snooping",
    "ip", "ipv6", "lldp", "qos", "radius-server", "router",
    "snmp-server", "snmpv3", "spanning-tree", "tacacs-server", "tftp",
    "web-management",
})


def _said_elsewhere(line: str) -> bool:
    """Whether *line*, which the walk reads nothing of, is said by
    another row or is no line of the config: a Tier-3 pattern gives it
    a row of its own (``_tier3_detection.is_an_aoss_section_line``),
    or it is the line ``show running-config`` prints above the config
    (:data:`_PRINTOUT_HEADER_RE`)."""
    return is_an_aoss_section_line(line) or _PRINTOUT_HEADER_RE.match(line) is not None


def _rows_for_what_no_reader_takes(lines: list[str], unread: Iterable[int]) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for the lines in column
    0 that nothing translates.

    A line in column 0 is a statement of the top level, or the header
    of a stanza whose lines are under it.  One the walk of
    :func:`parse_intent` reads nothing of (*unread*) -- no branch of it
    takes the line -- is in no output, and
    unless a Tier-3 pattern gives it a row of its own, it is the
    printout's own first line, or it is a word of a session
    (:data:`_SESSION_WORDS`), a row says so
    (``_tier3_detection.unread_top_level_rows``): a row of its command
    word (:data:`_COMMAND_WORDS`, :data:`_FAMILIES`), one for each kind
    of line, past ``_tier3_detection.LEFT_OUT_ROWS_SHOWN`` of them one
    that counts the rest; a line that begins with a word AOS-S
    configurations are not seen to begin with is counted in one row,
    with the number of the first such line and nothing of its text
    (``_tier3_detection.no_command_row``), which is no sign that the
    text was a config.  A line that does not begin with a letter is no
    command, and is not counted.

    Up to 0.7.7 only the kinds a Tier-3 pattern named had a row, and an
    AOS-S config's spanning tree, its authorised managers, its SSH and
    port-access settings, a second SNMP community, an SNMP host or a
    RADIUS server named by an IPv6 address, and every other line no
    branch reads were in no output and no row, in jobs that said
    ``completed``.  So every line the walk passes is said, as the
    Arista EOS, Cisco NX-OS, Aruba AOS-CX, Cisco IOS XR and OS10
    parsers say theirs.
    Not reached: a line of a stanza that the stanza's reader does not
    take -- indented, or in column 0 above the stanza's ``exit``
    (:func:`_ends_the_stanza`) -- and a banner, whose lines are text,
    emptied before any reader (:func:`without_banner_bodies`).  The
    lines of a context the top reads nothing of (``stacking``,
    ``device-profile``) are said by the row of its header, with
    their indentation or without (:func:`_past_a_line_nothing_reads`).

    Args:
        lines: The lines the walk is given, its banners emptied.
        unread: The index in *lines* of each line the walk reads
            nothing of.

    Returns:
        The rows, in the order their lines come; the row that counts
        lines with no known command word last.
    """
    numbers = set(unread)
    # The other lines are emptied, each keeping its number.
    text = "\n".join(line if n in numbers else "" for n, line in enumerate(ticked(lines)))
    return unread_top_level_rows(
        text,
        taken=_said_elsewhere,
        command_words=_COMMAND_WORDS,
        families=_FAMILIES,
        session_words=_SESSION_WORDS,
    )


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def without_a_common_indent(raw: str) -> str:
    """*raw* with the white space that every line holding something
    starts with taken off, or *raw* itself where none is common.

    A paste that put the same white space in front of every line -- a
    mail's quote, a block of a document -- was read as nothing, since
    the top of the config is read from column 0.  The switch reads a
    command and not its column (a context ends at its ``exit``, an
    ``end`` or a command that enters another), so such a text is the
    config the switch printed, its own indentation kept.  A line of
    white space alone is left as it is.  A text whose lines are
    indented unevenly at the top is not touched.
    """
    lines = raw.splitlines(keepends=True)
    common: str | None = None
    for line in ticked(lines):
        body = line.rstrip("\r\n")
        rest = body.lstrip(" \t")
        if not rest:
            continue
        lead = body[: len(body) - len(rest)]
        # White space, compared a character at a time, not a path.
        common = lead if common is None else os.path.commonprefix([common, lead])  # noqa: RUF071
        if not common:
            return raw
    if not common:
        return raw
    size = len(common)
    return "".join(
        line[size:] if line.startswith(common) else line for line in ticked(lines)
    )


def parse_intent(raw: str) -> CanonicalIntent:  # noqa: C901
    """Parse AOS-S ``show running-config`` text into a
    :class:`CanonicalIntent`.

    Raises:
        ParseError: On empty input or input that clearly isn't AOS-S
            CLI (XML or JSON); or if a banner cannot be told from the
            configuration (:func:`without_banner_bodies`).
    """
    if not raw.strip():
        raise ParseError(
            "aruba_aoss: empty input",
            snippet="",
        )
    # A banner is text, never lines of the config: every reader below --
    # the shape check, the release and the deployment's lines among
    # them -- is given the text with each banner's lines empty, each
    # keeping its number.
    # ``given``: the length of the text as it came, for the debug line
    # at the end.
    given = len(raw)
    # A paste that put the same white space in front of every line is
    # the config: before the banners, whose openers are read from
    # column 0 like the rest of the top.
    raw = without_a_common_indent(raw)
    raw = without_banner_bodies(raw)
    # Shape sanity — Round-4.2 shared helper tolerates leading
    # shell-echo / banner framing on real captures.
    shape = detect_input_shape(raw)
    if shape == "xml":
        raise ParseError(
            "aruba_aoss: input looks like XML, not AOS-S CLI.",
            snippet=raw.lstrip()[:120],
        )
    if shape == "json":
        raise ParseError(
            "aruba_aoss: input looks like JSON, not AOS-S CLI.",
            snippet=raw.lstrip()[:120],
        )

    intent = CanonicalIntent(
        source_vendor="aruba_aoss",
        source_format="cli-aruba-aoss",
    )
    intent.source_version = _extract_version(raw)

    lines = raw.splitlines()
    # One record for an interface and one for a LAG, however many
    # stanzas or ``trunk`` lines the text has for it.
    stanza_of: dict[str, CanonicalInterface] = {}
    lag_by_name: dict[str, CanonicalLAG] = {}
    # The ports each LAG has, so that a later ``trunk`` line for it
    # finds the ones it adds without reading the list again; and the
    # interfaces a second stanza was read into.
    members_of: dict[str, set[str]] = {}
    met_twice: dict[str, CanonicalInterface] = {}
    # What a line looks for among everything the earlier lines made is
    # found by key.  Looked for by reading the whole list -- per user
    # line, per RADIUS line, per trunk line, per VLAN stanza -- a config
    # of N such lines cost N squared.
    v3_users = GrowingIndex(
        lambda: intent.snmp.v3_users if intent.snmp is not None else _NO_USERS,
        lambda user: user.name,
    )
    # Whether the switch runs SNMPv3 (``[no] snmpv3 enable``, the later
    # line); with no such line it does not.
    snmpv3_enabled = False
    # Whether it answers a community at all, and lets one write
    # (:data:`_SNMPV3_REACH_RE`).
    snmp_reach: dict[str, bool] = {}
    # Whether only the hosts of a list may ask it
    # (:data:`_AUTHORIZED_MANAGERS_RE`).
    snmp_listed = False
    # Whether the switch routes (``ip routing``), and the routes each
    # ``ip default-gateway`` line made: which of them is in force is
    # known after the last line (:func:`_one_default`).
    routing = False
    gateways: list[CanonicalStaticRoute] = []
    # The lines of the hosts sent SNMPv3 notifications, by name, joined
    # after the last line: each notify entry's tag; each target
    # address's address, parameters and tag; each set of parameters'
    # user and level.  A later line of a name is what the switch holds.
    v3_notify: dict[str, str] = {}
    v3_targets: dict[str, tuple[str, str, str]] = {}
    v3_params: dict[str, tuple[str, str]] = {}
    radius_by_host = GrowingIndex(lambda: intent.radius_servers, lambda server: server.host)
    # The dict a trunk line used to build from every interface: of two
    # records of one name the later one answered.  (Two ``interface``
    # stanzas of one name are one record; a VLAN stanza met twice
    # still makes two ``Vlan<N>`` records.)
    iface_at_trunk = GrowingIndex(lambda: intent.interfaces, lambda iface: iface.name, last=True)
    # RADIUS servers a global ``radius-server key`` line may still have
    # to give its key to, and how many servers have been looked at.
    keyless: list[CanonicalRADIUSServer] = []
    servers_seen = 0
    # Which VLAN record a port is untagged in, and what each record has
    # since lost to a later line (taken out after the loop: until then
    # the record still lists it, and nothing in the loop reads an
    # earlier VLAN's list).
    memberships = _Memberships(intent)
    # The DHCP server's lines: what is in force is known after the last.
    dhcp = _DhcpServer()
    # The VLANs whose interface is a DHCP client (``ip address
    # dhcp-bootp``).
    dhcp_clients: set[int] = set()
    stated = AddressLines()
    # Whether the switch runs VRRP, read before the VLANs' groups are
    # decided, and what the VRRP groups' bodies state that the tree does
    # not hold.
    router_vrrp = _RouterVrrp(lines)
    vrrp_body = _VrrpBody(router_vrrp.on)
    # The resolvers, the time client and syslog: which time servers
    # the switch polls is known after the last line.
    plane = ManagementPlane(memberships.say)
    # The account each role has (the last line's), and each local user
    # by name (the last line's): the tree is given the two accounts
    # first, after the last line.
    by_role: dict[str, CanonicalLocalUser] = {}
    by_name: dict[str, CanonicalLocalUser] = {}
    ruled_groups = _groups_with_a_rule(lines)
    # The lines in column 0 the walk reads nothing of, which are rows
    # once the config has been read (`_rows_for_what_no_reader_takes`).
    unread: list[int] = []
    # The SNMP communities, each with what its line says
    # (:data:`_COMMUNITY_RO`).
    communities = Communities(default=False)
    i = 0
    while i < len(lines):
        tick()
        line = lines[i]
        stripped_line = line.strip()

        # Skip comments (AOS-S uses ';') and blank lines.
        if not stripped_line or stripped_line.startswith(";"):
            i += 1
            continue

        # Top-level lines start in column 0.
        if line[0].isspace():
            i += 1
            continue

        # Read, and said all the same as a line no reader takes: the tree
        # holds no switch's routing, and a target is not told to route.
        routes_or_not = _IP_ROUTING_RE.match(stripped_line)
        if routes_or_not:
            routing = routes_or_not.group(1) is None

        hm = _HOSTNAME_RE.match(stripped_line)
        if hm:
            intent.hostname = _unquote(hm.group(1))
            i += 1
            continue

        comm = _SNMP_COMMUNITY_LINE_RE.match(stripped_line)
        if comm:
            access, why = community_access(
                comm.group(2).split(), _COMMUNITY_RO, _COMMUNITY_RW,
            )
            communities.state(comm.group(1), access, why)
            i += 1
            continue

        system = _SNMP_SYSTEM_RE.match(stripped_line)
        if system:
            if intent.snmp is None:
                intent.snmp = CanonicalSNMP()
            fields, pos = stripped_line, system.end()
            while field := _SNMP_SYSTEM_FIELD_RE.match(fields, pos):
                quoted, bare = field.group(2), field.group(3)
                value = _unescape(quoted) if quoted is not None else bare.strip().strip('"')
                setattr(intent.snmp, field.group(1).lower(), value)
                if bare is not None:
                    break
                pos = field.end()
            i += 1
            continue

        snmp_host = _SNMP_HOST_RE.match(stripped_line)
        if snmp_host and _sends_informs(stripped_line, snmp_host) and (
            _INFORM_SETTINGS.search(stripped_line[snmp_host.end():])
        ):
            unread.append(i)
            i += 1
            continue
        if snmp_host:
            if intent.snmp is None:
                intent.snmp = CanonicalSNMP()
            quoted, bare = snmp_host.group(2), snmp_host.group(3)
            if quoted is not None:
                community = _unescape(quoted)
            elif bare is not None and (
                _names_a_community(stripped_line, snmp_host)
                or bare.lower() not in _HOST_SETTINGS
            ):
                community = bare
            else:
                community = ""
            intent.snmp.trap_hosts.append(CanonicalSNMPTrapHost(
                address=snmp_host.group(1), community=community,
                notification=(
                    "inform" if _sends_informs(stripped_line, snmp_host)
                    else "trap"
                ),
            ))
            i += 1
            continue

        # ``[no] snmpv3 enable``: the later line is what the switch runs
        # (:data:`_SNMPV3_ENABLE_RE`).
        v3_on = _SNMPV3_ENABLE_RE.match(stripped_line)
        if v3_on:
            snmpv3_enabled = v3_on.group(1) is None
            i += 1
            continue

        reach = _SNMPV3_REACH_RE.match(stripped_line)
        if reach:
            snmp_reach[reach.group(2).lower()] = reach.group(1) is None
            i += 1
            continue

        # The list itself is in no output: the line goes on to the rows
        # of what no reader takes.
        managers = _AUTHORIZED_MANAGERS_RE.match(stripped_line)
        if managers and _limits_snmp(managers.group(1).split()):
            snmp_listed = True

        # SNMPv3 user line: ``snmpv3 user "<name>" auth <p> "<k>"
        # priv <p> "<k>"``.  Group binding comes on a separate
        # ``snmpv3 group`` line — order agnostic.  If a group
        # binding processed earlier created a stub record for
        # this name, we merge instead of appending.
        v3u = _SNMPV3_USER_RE.match(stripped_line)
        if v3u:
            if intent.snmp is None:
                intent.snmp = CanonicalSNMP()
            name, auth_p, auth_pw, priv_p, priv_pw = v3u.groups()
            priv_norm = ""
            if priv_p:
                pl = priv_p.lower()
                priv_norm = "aes128" if pl == "aes" else pl
            existing = v3_users.get(name)
            if existing is not None:
                existing.auth_protocol = (auth_p or "").lower()
                existing.auth_passphrase = auth_pw or ""
                existing.priv_protocol = priv_norm
                existing.priv_passphrase = priv_pw or ""
            else:
                intent.snmp.v3_users.append(CanonicalSNMPv3User(
                    name=name,
                    auth_protocol=(auth_p or "").lower(),
                    auth_passphrase=auth_pw or "",
                    priv_protocol=priv_norm,
                    priv_passphrase=priv_pw or "",
                ))
            i += 1
            continue

        # SNMPv3 group binding — attach the group to the matching
        # user record.  Order-agnostic: group lines may appear
        # before or after the user declaration in real configs.
        v3g = _SNMPV3_GROUP_BIND_RE.match(stripped_line)
        if v3g:
            if intent.snmp is None:
                intent.snmp = CanonicalSNMP()
            group_name, user_name = v3g.groups()
            bound = v3_users.get(user_name)
            found = bound is not None
            if bound is not None:
                bound.group = group_name
            if not found:
                # Group declared for user we haven't seen yet —
                # create a stub; later ``snmpv3 user`` merges.
                intent.snmp.v3_users.append(CanonicalSNMPv3User(
                    name=user_name,
                    group=group_name,
                ))
            i += 1
            continue

        # The three lines of a host sent SNMPv3 notifications, joined
        # after the last line (:data:`_SNMPV3_NOTIFY_RE`).
        v3n = _SNMPV3_NOTIFY_RE.match(stripped_line)
        if v3n and (v3n.group(3) or "").lower() == "inform":
            unread.append(i)
            i += 1
            continue
        if v3n:
            v3_notify[v3n.group(1)] = v3n.group(2)
            i += 1
            continue
        v3t = _SNMPV3_TARGET_RE.match(stripped_line)
        if v3t:
            v3_targets[v3t.group(1)] = (v3t.group(3), v3t.group(2), v3t.group(4))
            i += 1
            continue
        v3p = _SNMPV3_PARAMS_RE.match(stripped_line)
        if v3p:
            v3_params[v3p.group(1)] = (v3p.group(2), v3p.group(3).lower())
            i += 1
            continue

        if _MANAGEMENT_LINE_RE.match(stripped_line):
            plane.read(stripped_line)
            i += 1
            continue

        gw = _DEFAULT_GW_RE.match(stripped_line)
        if gw:
            gateways.append(CanonicalStaticRoute(
                destination="0.0.0.0/0",
                gateway=gw.group(1),
            ))
            intent.static_routes.append(gateways[-1])
            i += 1
            continue

        rt6 = _IPV6_ROUTE_RE.match(stripped_line)
        if rt6:
            intent.static_routes.append(CanonicalStaticRoute(
                destination=rt6.group(1),  # already <prefix>/<len>
                gateway=rt6.group(2),
                metric=int(rt6.group(3)) if rt6.group(3) else 0,
            ))
            i += 1
            continue

        rt6n = _IPV6_ROUTE_NAMED_RE.match(stripped_line)
        if rt6n:
            intent.static_routes.append(CanonicalStaticRoute(
                destination=rt6n.group(1),
                interface=f"Vlan{int(rt6n.group(2))}" if rt6n.group(2) else DISCARD_HOP,
                metric=int(rt6n.group(4)) if rt6n.group(4) else 0,
            ))
            i += 1
            continue

        rt = _IP_ROUTE_RE.match(stripped_line)
        if rt:
            # Three-form parse: see _IP_ROUTE_RE above.
            intent.static_routes.append(CanonicalStaticRoute(
                destination=_route_destination(rt.group(1), rt.group(2)),
                gateway=rt.group(3),
                metric=int(rt.group(4)) if rt.group(4) else 0,
            ))
            i += 1
            continue

        rtn = _IP_ROUTE_NAMED_RE.match(stripped_line)
        if rtn:
            intent.static_routes.append(CanonicalStaticRoute(
                destination=_route_destination(rtn.group(1), rtn.group(2)),
                interface=f"Vlan{int(rtn.group(3))}" if rtn.group(3) else DISCARD_HOP,
                metric=int(rtn.group(5)) if rtn.group(5) else 0,
            ))
            i += 1
            continue

        if _ANY_ROUTE_RE.match(stripped_line):
            memberships.say(
                f"{_shown(stripped_line)} (a static route in a form this parser "
                f"does not read; not translated)",
                holds=True,
            )
            i += 1
            continue

        rad = _RADIUS_HOST_RE.match(stripped_line)
        if rad:
            # AOS-S can emit any of:
            #   radius-server host 10.0.0.4
            #   radius-server host 10.0.0.4 key "secret"
            #   radius-server host 10.0.0.4 auth-port 1812 acct-port 1813
            #   radius-server host 10.0.0.4 auth-port 1812 acct-port 1813
            #     key "secret"
            # In the keyless form the shared secret lives on a
            # separate ``radius-server key`` line that applies
            # globally — we capture that into a local, then
            # backfill hostless servers after the parse loop.
            # Repeated ``radius-server host <ip>`` lines refine
            # the same entry (cumulative-update grammar): the
            # parser folds port / key clauses onto the existing
            # record rather than creating duplicates.
            host = rad.group(1)
            rest = rad.group(2) or ""
            auth_port = None
            acct_port = None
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
            km = _RADIUS_INLINE_KEY_RE.search(rest)
            if km:
                key = _radius_key(km.group(1), km.group(2))
            existing = radius_by_host.get(host)
            if existing is None:
                intent.radius_servers.append(CanonicalRADIUSServer(
                    host=host,
                    key=key,
                    auth_port=auth_port if auth_port is not None else 1812,
                    acct_port=acct_port if acct_port is not None else 1813,
                ))
            else:
                if key and not existing.key:
                    existing.key = key
                if auth_port is not None:
                    existing.auth_port = auth_port
                if acct_port is not None:
                    existing.acct_port = acct_port
            i += 1
            continue

        rk = _RADIUS_KEY_GLOBAL_RE.match(stripped_line)
        if rk:
            # Global-scope key — apply to any RADIUS server that
            # didn't carry its own inline key.
            global_key = _radius_key(rk.group(1), rk.group(2))
            # Only a server with no key can take it.  Those are kept
            # apart, and every server is looked at once to find them.
            # An empty key gives nothing to anyone: after it every
            # server is as it was, and none is read.
            if global_key:
                while servers_seen < len(intent.radius_servers):
                    server = intent.radius_servers[servers_seen]
                    servers_seen += 1
                    if not server.key:
                        keyless.append(server)
                for server in ticked(keyless):
                    if not server.key:
                        server.key = global_key
                keyless = []
            i += 1
            continue

        pwd = _PASSWORD_LINE_RE.match(stripped_line)
        encrypted = None if pwd else _ENCRYPTED_PASSWORD_LINE_RE.match(stripped_line)
        if pwd:
            role, named = pwd.group(1).lower(), pwd.group(2)
            # The algorithm is kept on the hash (``sha1:<hash>``), so
            # that the renderer writes the line's form again.
            hashed, i = _hash_read(pwd.group(3), pwd.group(4), lines, i)
        elif encrypted:
            role, named = encrypted.group(1).lower(), encrypted.group(2)
            # The switch's ciphertext, behind a tag that only AOS-S
            # takes (``aoss_encrypted:<ciphertext>``).
            hashed, i = _hash_read(AOSS_ENCRYPTED, encrypted.group(3), lines, i)
        if pwd or encrypted:
            if role in by_role:
                memberships.say(
                    f'password {role} (a later "password {role}" line sets the '
                    f"same account, as on the switch; not translated)"
                )
            by_role[role] = CanonicalLocalUser(
                name=_word(named) or role,
                privilege_level=15 if role == "manager" else 1,
                hashed_password=hashed,
                role=role,
            )
            continue

        local = _LOCAL_USER_LINE_RE.match(stripped_line)
        if local:
            name, group = _word(local.group(1)), _word(local.group(2))
            hashed, i = _hash_read(local.group(3), local.group(4), lines, i)
            if by_name.pop(name, None) is not None:
                memberships.say(
                    "aaa authentication local-user (a later line names the same "
                    "user and sets the account; not translated)"
                )
            if not _PREDEFINED_GROUP_RE.fullmatch(group):
                memberships.say(
                    "aaa authentication local-user ... group (a group other than "
                    "the switch's Level-0 to Level-15: what it allows is not "
                    "translated, and the user is read at privilege level 1)"
                )
            # The group is not a role: no other platform has it.
            by_name[name] = CanonicalLocalUser(
                name=name,
                privilege_level=(
                    1 if group in ruled_groups else _privilege_of_group(group)
                ),
                hashed_password=hashed,
            )
            continue

        if _LOCAL_USER_OTHER_RE.match(stripped_line):
            memberships.say(
                "aaa authentication local-user (a line that sets no account: a "
                "password policy, or a form not read; not translated)"
            )
            i += 1
            continue

        tk = _TRUNK_LINE_RE.match(stripped_line)
        if tk:
            lag = _build_lag_from_trunk_line(tk)
            defined = None if lag is None else lag_by_name.get(lag.name)
            # The ports THIS line names: the only ones it can add or
            # link.  Going through every port the LAG already had,
            # once per line, cost the square of the lines one LAG is
            # given.
            named_here = [] if lag is None else lag.members
            if lag is not None and defined is not None:
                # A second ``trunk`` line for a LAG adds its ports to
                # the first: one LAG, one record.
                have = members_of[lag.name]
                fresh = [member for member in named_here if member not in have]
                have.update(fresh)
                defined.members.extend(fresh)
                lag = defined
            elif lag is not None:
                lag_by_name[lag.name] = lag
                members_of[lag.name] = set(lag.members)
                intent.lags.append(lag)
            if lag is not None:
                # Reverse-link each member to this LAG so the
                # canonical tree stays consistent.  (The members of
                # earlier lines were linked at their own line, and
                # the pass after the loop links every one again.)
                for member in named_here:
                    m_iface = iface_at_trunk.get(member)
                    if m_iface is not None and m_iface.lag_member_of is None:
                        m_iface.lag_member_of = lag.name
            i += 1
            continue

        vm = _VLAN_HEADER_RE.match(stripped_line)
        if vm:
            vlan_id = int(vm.group(1))
            # What the stanzas before this one of the VLAN stated.
            was_client = vlan_id in dhcp_clients
            had_client_v6 = stated.client(f"Vlan{vlan_id}")
            vlan, vrrp_groups, svi_ipv6, next_i = _parse_vlan_stanza(
                lines, i + 1, vlan_id, dhcp_vlans=dhcp.vlans, vrrp_body=vrrp_body,
                clients=dhcp_clients, stated=stated,
            )
            # Aruba AOS-S VLAN reassignment semantic: when a port
            # is added to a later VLAN's ``untagged`` list, it is
            # *moved* from any earlier VLAN's ``untagged`` list.
            # The VLAN-1 (DEFAULT_VLAN) stanza may claim every
            # port via ``untagged 1/1-1/24`` while subsequent VLAN
            # stanzas reassign sub-ranges of those same ports
            # (``vlan 20 / untagged 1/1-1/12``).  Without override
            # semantics the parser collects both memberships and
            # cross-vendor renderers (Junos / Arista) silently
            # drop the more-specific assignment because their
            # access-port semantic is single-VLAN-per-port.  HPE
            # Aruba 2930F config guide ("Configuring VLANs / VLAN
            # port assignments") confirms move-on-reassign as the
            # canonical AOS-Switch behaviour.
            #
            # A port is untagged in one record at a time, so the record
            # that loses it is found by the port -- not by reading
            # every earlier VLAN for every stanza, which made a config
            # of N stanzas cost N squared.
            memberships.vlan_read(vlan)
            intent.vlans.append(vlan)
            # SVI absorption — codepath 1 of 3.  See
            # ._svi_absorption for the full rule.  AOS-S packs
            # the SVI L3 inside the `vlan` stanza; we promote it
            # to a canonical ``Vlan<N>`` CanonicalInterface here
            # so downstream consumers (and renderers of *other*
            # vendors that DO use ``interface Vlan<N>``) see the
            # L3 record at the canonical location.  VRRP groups
            # parsed from the nested ``vrrp vrid N`` blocks
            # attach to this same Vlan<N> interface — VRRP is an
            # interface property in the canonical model.
            #
            # When the VLAN has VRRP groups but NO L3 address
            # (pathological AOS-S — a vrid sub-block normally
            # implies an SVI), we still synthesise the Vlan<N>
            # interface so the groups have somewhere to attach.
            # Render path is robust to either input shape.
            # A VLAN whose interface is a DHCP client is given one too,
            # by the stanza that says so: one of the same VLAN after it
            # makes no record for a client it does not state.  A record
            # it makes for an address of its own holds the client all the
            # same: a renderer reads the two from one record, and writes
            # neither in silence.  The IPv6 client is put on the records
            # at the end (``AddressLines.finish``), since a later stanza
            # may take it back.
            client = vlan_id in dhcp_clients and not was_client
            v6_client = stated.client(f"Vlan{vlan_id}") and not had_client_v6
            if vlan.ipv4_addresses or vrrp_groups or svi_ipv6 or client or v6_client:
                intent.interfaces.append(CanonicalInterface(
                    name=f"Vlan{vlan_id}",
                    description=vlan.name,
                    enabled=True,
                    interface_type="ianaift:l3ipvlan",
                    dhcp_client=vlan_id in dhcp_clients,
                    ipv4_addresses=list(vlan.ipv4_addresses),
                    ipv6_addresses=list(svi_ipv6),
                    vrrp_groups=list(vrrp_groups),
                ))
            i = next_i
            continue

        # ``interface <ports> tagged vlan <ids>`` on one line: a port's
        # VLANs, stated at the top.  It enters no context and names no
        # interface of its own.
        port_vlans = _GLOBAL_PORT_VLAN_RE.match(stripped_line)
        if port_vlans:
            memberships.port_line(
                _parse_port_list(port_vlans.group(2)), port_vlans.group(1),
                port_vlans.group(3), port_vlans.group(4), " ".join(stripped_line.split()),
                counted=True,
            )
            i += 1
            continue

        if _OOBM_HEADER_RE.match(stripped_line):
            i = _past_the_oobm_stanza(lines, i + 1)
            continue

        # The switch's VRRP context, read before the walk
        # (:class:`_RouterVrrp`).
        if _ROUTER_VRRP_RE.match(stripped_line):
            i = router_vrrp.ends.get(i, i + 1)
            continue

        # The switch's own DHCP server (:class:`_DhcpServer`): a pool's
        # stanza, a pool's statement given from the top, and the lines
        # that enable the server or set something of it.
        pool_header = _DHCP_POOL_HEADER_RE.match(stripped_line)
        if pool_header:
            pool = dhcp.pool(_unquote(pool_header.group(1)))
            if pool_header.group(2):
                _read_pool_statement(pool, pool_header.group(2))
                i += 1
            else:
                i = _parse_dhcp_pool_stanza(lines, i + 1, pool)
            continue
        server_line = _DHCP_SERVER_LINE_RE.match(stripped_line)
        if server_line:
            dhcp.server_line(
                bool(server_line.group(1)), server_line.group(2), stripped_line[server_line.end():],
            )
            i += 1
            continue

        loopback = _LOOPBACK_HEADER_RE.match(stripped_line)
        im = (
            loopback
            or _IFACE_HEADER_RE.match(stripped_line)
            or _PORT_LIST_HEADER_RE.match(stripped_line)
        )
        if im:
            # ``interface loopback 1`` is the loopback ``loopback1``.
            iface_name = (
                f"loopback{loopback.group(1)}" if loopback
                else one_spelling(im.group(1).strip('"'))
            )
            # ``interface 1-4`` or ``interface 1,3``: a context for the
            # ports the header names, and no record named after the
            # list.  Its VLAN lines are each port's; anything else it
            # sets is said, not translated.
            ports = _parse_port_list(iface_name)
            several = len(ports) > 1
            # A second stanza for an interface goes on with the first,
            # as the device reads them: one interface, one record.
            earlier = None if several else stanza_of.get(iface_name)
            vlan_lines: list[re.Match[str]] = []
            iface, next_i = _parse_interface_stanza(
                lines, i + 1, iface_name, into=earlier, vlan_lines=vlan_lines,
                loopback=loopback is not None, stated=stated,
            )
            if several:
                if iface != _fresh_record(iface_name):
                    memberships.say(
                        f"{_shown(f'interface {iface_name}')} (a context for several ports: what it "
                        f"sets other than their VLANs is not translated)"
                    )
            elif earlier is None:
                stanza_of[iface_name] = iface
                intent.interfaces.append(iface)
            else:
                met_twice[iface_name] = iface
            # The stanza's VLAN lines, where they stand in the text:
            # no ``vlan`` stanza can come between them and its header.
            # Each stamps every port of the header again, and is
            # counted for all of them (``counted=False``).
            for found in ticked(vlan_lines):
                memberships.port_line(
                    ports, found.group(1), found.group(2), found.group(3),
                    f"{'no ' if found.group(1) else ''}interface {iface_name} "
                    f"{found.group(2)} vlan {found.group(3)}",
                    counted=False,
                )
            i = next_i
            continue

        # A line no branch above reads: a row says it, after the loop.
        # The header of a context nothing reads says its body too.
        unread.append(i)
        i = _past_a_line_nothing_reads(lines, i)

    # The two accounts first, as the switch prints them, then the local
    # users: the AOS-S renderer gives the manager slot to the first user
    # of privilege 15, which is the manager's line and not a Level-15
    # user printed above it.
    intent.local_users = [
        *(by_role[role] for role in ("manager", "operator") if role in by_role),
        *by_name.values(),
    ]

    # What each VLAN lost to a later line leaves it now, and what a
    # VLAN lists both tagged and untagged is left out and said.
    memberships.finish()
    memberships.one_participation(intent.vlans)
    # The DHCP server's pools, once every VLAN has its addresses: what
    # is in force and has no place in the tree is said with the lines
    # above, and what is not in force is left out and said after them.
    intent.dhcp_servers, dhcp_left_out = dhcp.finish(intent.vlans, memberships.say)
    # The management plane: a time server the switch does not poll is
    # left out and said after the DHCP server's statements.
    plane_read = plane.finish()
    intent.domain = plane_read.domain
    intent.dns_servers = plane_read.dns_servers
    intent.ntp_servers = plane_read.ntp_servers
    intent.syslog_servers = plane_read.syslog_servers
    intent.timezone = plane_read.timezone
    # The communities, once a later line has said all it does of each.
    reach_rows: list[str] = []
    if snmp_reach.get("only"):
        communities.set_aside(ANSWERED_IN_V3_ONLY)
    elif snmp_listed:
        communities.set_aside(LISTED_WITH_THE_AGENT)
    elif snmp_reach.get("restricted-access") and (wrote := communities.read_only()):
        reach_rows = [
            f"snmpv3 restricted-access: {wrote} community(ies) with write "
            "access translated as read-only, since the source lets no SNMPv1 "
            "or SNMPv2c message write"
        ]
    read_communities = communities.read()
    if read_communities:
        if intent.snmp is None:
            intent.snmp = CanonicalSNMP()
        intent.snmp.communities = read_communities
    # The hosts sent SNMPv3 notifications: a target address that a
    # notify entry's tag selects, sent as the user and at the level its
    # parameters name.  One that no tag selects, or whose parameters
    # are not stated in a form read, is counted in a row that names
    # none of them.
    v3_tags = set(v3_notify.values())
    v3_hosts_unread = 0
    for address, params_name, tag in ticked(v3_targets.values()):
        sent = v3_params.get(params_name)
        if sent is None or tag not in v3_tags:
            v3_hosts_unread += 1
            continue
        if intent.snmp is None:
            intent.snmp = CanonicalSNMP()
        intent.snmp.trap_hosts.append(CanonicalSNMPTrapHost(
            address=address, v3_user=sent[0], security_level=sent[1],
        ))
    v3_host_rows = [
        f"snmpv3 targetaddress ({v3_hosts_unread} target address(es) that "
        f"no notify entry's tag selects, or whose params are not stated in "
        f"a form this parser reads; not translated)"
    ] if v3_hosts_unread else []
    # An SNMPv3 user of a switch that does not run SNMPv3 is a statement
    # the switch holds and answers no one as: left out, and said after
    # the time servers.  Written for a target that runs SNMPv3, it would
    # be answered there.
    snmpv3_left_out: list[tuple[str, tuple[str, ...]]] = []
    if intent.snmp is not None and intent.snmp.v3_users and not snmpv3_enabled:
        snmpv3_left_out = [("snmpv3-off", ("snmpv3", "user"))] * len(intent.snmp.v3_users)
        intent.snmp.v3_users = []
        snmp = intent.snmp
        if not (snmp.communities or snmp.location or snmp.contact or snmp.trap_hosts):
            intent.snmp = None
    if snmp_listed:
        reach_rows += every_user_left_out(
            intent.snmp, "snmpv3 user",
            "answered only to the hosts of a list over all of SNMP "
            "(ip | ipv6 authorized-managers), which the tree has no form for",
        )
        if says_nothing(intent.snmp):
            intent.snmp = None
    defaults_left_out = _one_default(intent, gateways, routing)
    address_rows = stated.finish(intent.interfaces)
    intent.dropped_tier3_sections = [
        *memberships.rows(),
        *address_rows,
        *plane_read.zone_rows,
        *left_out_rows(
            [
                *defaults_left_out,
                *dhcp_left_out, *plane_read.left_out, *snmpv3_left_out,
                *vrrp_body.left_out(),
            ],
            rest="disabled",
        ),
        *vrrp_body.rows(),
        *router_vrrp.rows(),
        *communities.rows("snmp-server community"),
        *reach_rows,
        *v3_host_rows,
        *rows_with(
            _rows_for_what_no_reader_takes(lines, unread),
            _SAID_OF_MANAGERS | (_MAY_LIMIT_SNMP if intent.snmp is not None else {}),
        ),
        *rows_of_server_groups("\n".join(lines)),
    ]

    # LAG-member linkage post-pass.  The inline linking at the
    # ``trunk`` line above only catches members whose
    # ``interface <name>`` stanzas appeared EARLIER in the
    # source text.  AOS-S's native export orders interfaces
    # before trunks so the inline path works for same-vendor
    # round-trip on device-captured configs.  Our own renderer
    # (and some cross-vendor source orderings) emit trunks
    # first, so we re-link exhaustively here once both lists
    # are fully populated.  Idempotent — skip members that
    # already carry a linkage.
    iface_by_name = {i.name: i for i in intent.interfaces}
    for lag in intent.lags:
        for member in lag.members:
            m_iface = iface_by_name.get(member)
            if m_iface is not None and m_iface.lag_member_of is None:
                m_iface.lag_member_of = lag.name

    # A stanza met twice states its addresses twice, and that is one
    # address each: the first statement keeps its place.  Done here,
    # once and by key -- looking through the list at every line would
    # cost the square of the lines one interface is given.
    for again in met_twice.values():
        again.ipv4_addresses = _stated_once(
            again.ipv4_addresses, lambda a: (a.ip, a.prefix_length),
        )
        again.ipv6_addresses = _stated_once(
            again.ipv6_addresses, lambda a: (a.ip, a.prefix_length, a.scope),
        )

    # What the port lists hold, counted before anything sorts or
    # copies them: a list written name by name passed no range.
    census(intent)

    _one_name_per_lag(intent)

    # A port that only a VLAN's list or a ``trunk`` line names is a
    # port of the device, and gets its record here.  Two things fix
    # the place: it is after ``census`` above, which holds such ports
    # to their own limit while they have no record, and before the
    # mirrors below, which give every record its VLANs.
    _a_record_for_every_port_named(intent, also=memberships.not_chosen)

    # Bug 3 transpose: mirror any per-port switchport state into the
    # VLAN-centric tagged_ports / untagged_ports lists.  AOS-S source
    # is natively VLAN-centric so this is normally a no-op against
    # native captures, but cross-vendor parses that arrive here with
    # per-iface switchport_mode / access_vlan / trunk_allowed_vlans
    # populated (e.g. via shared post-passes) need the projection so
    # round-trip stability is preserved.  See translator-plans.txt BUG 3.
    from ...canonical.transforms import (
        project_switchport_to_vlan,
        project_vlan_to_switchport,
    )
    project_switchport_to_vlan(intent)
    # Inverse projection: AOS-S native source is VLAN-centric — its
    # ``vlan N { tagged <ports> }`` stanzas carry the membership and
    # the per-iface stanzas have NO ``switchport_mode`` /
    # ``trunk_allowed_vlans`` lines.  Without this mirror, any cell
    # that exits Aruba parse with a VLAN-centric tree leaves
    # ``interfaces[].switchport_mode`` and ``trunk_allowed_vlans``
    # blank, and a target that writes a port's VLANs from the port's
    # own record writes none.
    #
    # The ``interface`` stanzas are NOT the port inventory -- the
    # device prints one only for a port with a setting of its own, and
    # a switch's own config can have none at all -- so every port a
    # list names was given its record above, and this fills all of
    # them.  ``synthesise_missing=False`` because no port is left for
    # the projection to make, and the record it would make is not the
    # one this parser makes for a stanza: it has no interface type,
    # and a config and its own rendering would then parse differently.
    project_vlan_to_switchport(intent, synthesise_missing=False)

    logger.debug(
        "aruba_aoss parsed: hostname=%r ifaces=%d vlans=%d "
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
