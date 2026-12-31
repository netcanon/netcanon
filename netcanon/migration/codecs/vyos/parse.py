"""
Parse path for VyOS (``config.boot`` / ``show configuration`` curly-brace
form).

Public function: :func:`parse_intent` — raw text in,
:class:`CanonicalIntent` out.  Targets the VyOS router/firewall NOS
(Debian-derived; the OSS Vyatta successor) on VyOS 1.3 / 1.4 / rolling.

VyOS stores its configuration as a JunOS-style **curly-brace tree** —
NOT the line-oriented CLI of the other text codecs and NOT the Junos
``set``-form the ``juniper_junos`` codec consumes::

    interfaces {
        ethernet eth0 {
            address 10.0.0.1/30
            description "uplink"
        }
        loopback lo {
            address 10.255.0.1/32
        }
    }
    protocols {
        static {
            route 0.0.0.0/0 {
                next-hop 10.0.0.2 {
                    distance 1
                }
            }
        }
    }
    system {
        host-name vyos-router
    }
    // vyos-config-version: "..."

Phase 1 (Tier-1) surface:

* ``system host-name <name>`` → :attr:`CanonicalIntent.hostname`.
* ``interfaces ethernet <ethN>`` / ``loopback <lo>`` / ``dummy <dumN>``
  blocks → :class:`CanonicalInterface` carrying ``address`` (IPv4 / IPv6
  CIDR, or ``dhcp`` / ``dhcpv6``), ``ipv6 address autoconf`` (an
  address made from a router's advertisements), ``description``,
  ``disable`` (→ admin-down; VyOS interfaces are UP by default), and
  ``mtu``.
* ``ethernet <ethN> { vif <vid> { ... } }`` → a sub-interface
  :class:`CanonicalInterface` named ``<ethN>.<vid>`` (router-on-a-stick
  VLAN tagging).
* ``protocols static route <CIDR> { next-hop <ip> { distance <N> } }``
  (+ ``route6``) → :class:`CanonicalStaticRoute`; so are a route out
  an interface (``interface <name>``, and 1.3's ``interface-route
  <CIDR> { next-hop-interface <name> }``), the interface a next hop
  names (``next-hop <ip> { interface <name> }``) and ``blackhole``
  (a route to the tree's discard, ``Null0``).

Grammar notes that shape the walker:

* **No statement terminators** — VyOS uses bare newlines inside ``{ }``
  blocks (unlike Junos curly-form which terminates leaves with ``;``).
  This is the cheap structural discriminator from a Junos
  ``show configuration`` capture (handled in the probe).
* **Values may be quoted or bare** — VyOS 1.4+ quotes leaf values
  (``address "10.0.0.1/30"``); older 1.3 / 1.4-rolling configs leave
  them bare.  :func:`_unquote` strips an optional matching ``'``/``"``
  pair so the canonical value is quote-agnostic (round-trip stable).
* **Comments** — ``/* ... */`` node comments and ``//`` trailer lines
  (incl. the ``// vyos-config-version`` stamp) are skipped.
* **A node with nothing under it is printed on one line** —
  ``server time1.vyos.net { }``, ``loopback lo { }``, ``disable { }``.
  Such a line opens a block and closes it, or, where its one word is a
  leaf (:data:`_SETFORM_LEAVES`), is that leaf with no value: the same
  reading the set-form reader gives the path.  Read as a leaf, the
  braces were part of a name (an NTP server ``time1.vyos.net { }`` on
  every target) and an empty ``loopback lo`` was no interface.

Phase 2 added ``bonding`` LAGs, ``system login`` local users, and
``system`` / ``service`` NTP servers.  Phase 3 added ``service snmp``
(v1/v2c community + location / contact + v3 USM users) and VRF (``vrf
name <X> { table <N> }`` routing instances + the per-interface ``vrf
<X>`` binding).  **Phase 5** (this commit) adds ``interfaces vxlan
vxlanN`` netdevs → :class:`CanonicalVxlan` (one VNI per netdev:
``vni`` / ``source-address`` / ``group`` / ``remote`` / ``port``).  A
``source-address`` is an address, in ``source_address``, and the
interface whose first address it is goes in ``source_interface``; a
``source-interface`` is the device the VXLAN rides on, in
``source_interface`` alone (up to 0.8.2 both were put in
``source_interface``, and EOS, IOS-XE, NX-OS and Junos wrote an
address where an interface name goes).  A device that states
``disable`` is left out with its VNI and its map, in a left-out row;
the device's other settings (its own address, its MTU, a
``parameters`` node) are named by their words in a row, and a device
with no VNI and no map in another (up to 0.8.2 all of it was left out
with nothing said, and a disabled VNI was written live).

**set-form input**: the parser also accepts VyOS *set-form* text (the
output of ``show configuration commands`` — a flat sequence of ``set
<path> [value]`` lines).  :func:`_setform_to_brace` converts it to the
equivalent curly-brace text up front, so the brace-stack walker (and
every phase of its dispatch) runs unchanged — mirroring how the
``juniper_junos`` codec converts block-form to set-form ahead of its
set-parser.  The conversion is idempotent on curly-brace input.  Render
always emits curly-brace ``config.boot`` (the native backup form); a
``set``-form-in / ``set``-form-out round-trip is not a goal.

Not translated: the Tier-3 ``protocols bgp/ospf`` / ``nat`` /
``firewall`` / ``policy`` / ``vpn`` blocks (the detector's rows); and
every other node in the top two levels that no reader here takes --
the remaining ``service`` blocks (SSH, DHCP, DNS), ``system syslog``,
the VXLAN-to-bridge L2 binding (``interfaces bridge``), ``qos`` --
each a row that is the node's path (``service ssh``), never a name or
a value under it.  The lines in no node this parser knows are counted
in one row that shows none of their text.  Up to 0.8.2 the second
kind was dropped with nothing said.  What a node a reader takes holds
that the reader does not take (a setting of an ``interfaces ethernet``
node) is not reached by those rows; the RADIUS and TACACS+ servers of
``system login`` have rows of their own (:mod:`.login_servers`).

A static route is read at the top of the config (the global table)
and under ``vrf name <X>`` (a route of VRF X: VyOS, "VRF", ``set
vrf name <name> protocols static ...``).  A next hop that names
another VRF (``next-hop <address> vrf <name>``, the route leaking of
the same page) and a next hop VyOS holds disabled (``next-hop
<address> disable``: "Disable the route via the specified next-hop
IP address") are left out, and a row says so.  So are the forms the
tree has no form for: a ``reject`` route (it discards with an ICMP
error to the sender, which the tree's one discard does not say), a
route through the gateway DHCP gives an interface
(``dhcp-interface``), a route of another routing table (``table
<N>``, which policy routing uses), a route through SRv6
``segments``, and a route that states no next hop at all.  Up to 0.7.7 each of them was dropped with nothing
said, and so was every interface route and ``blackhole``.

An SNMP agent bound to a VRF (``service snmp vrf <name>``, other than
``default``) runs in it: vyos-1x starts snmpd under ``ip vrf exec
<name>`` (``data/templates/snmp/override.conf.j2``).  The tree holds
no agent's VRF, and every output answers a community or a user, and
sends a trap, in the global table.  So under such a binding no
community, SNMPv3 user or trap target is read, and a row counts each;
the location and contact are.  Up to 0.8.2 the binding was passed
over with nothing said.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from bisect import bisect_left

from ..._bonds import hash_not_read_row
from ..._filters_in_use import VYOS_USE_DEPTH, FiltersInUse, VyosBaseChains, vyos_filter_in_use
from ..._tier3_detection import (
    VYOS_SECTION_DEPTH,
    filter_rows,
    left_out_rows,
    row_that_holds_the_job,
    unread_node_rows,
    vyos_section_row,
    vyos_section_rows,
)
from ..._time_zones import unread_zone_row, zone_name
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
    CanonicalVxlan,
)
from ...limits import charge, ticked
from .._helpers import (
    EVERY_VLAN_ID,
    RESTRICTED,
    TRAP_PORT,
    Communities,
    Uniques,
    V3Groups,
    _is_link_local_v6,
    a_few_named,
    a_tag,
    next_hop_elsewhere_rows,
    server_elsewhere_rows,
    unread_tags_row,
    vtep_source_by_its_address,
)
from .._input_shape import detect_input_shape
from .._made_addresses import MadeAddresses, stay_routed
from .._snmp_reach import answered_in_part
from ..base import ParseError
from .bridges import VyosBridges
from .login_servers import LoginServers
from .other_interfaces import OtherInterfaces
from .snmp_targets import ROW as _V3_TARGET_ROW
from .snmp_targets import V3TrapTargets
from .tunnels import Tunnels

logger = logging.getLogger(__name__)


#: The ``level`` of a login user with every right, which is what a user
#: that states none has: "Setting the level to admin is optional, all
#: accounts on the system will have admin privileges" (VyOS 1.2,
#: "Login", which lists ``admin`` and ``operator``:
#: https://docs.vyos.io/en/1.2/_sources/configuration/system/login.rst.txt).
#: ``operator`` was a shell with the operational commands only; 1.3 took
#: ``level`` away (https://vyos.dev/T1323), and the rolling release has
#: operators again since 2025, as ``operator group <g>`` of the user,
#: with the commands each group allows
#: (https://blog.vyos.io/vyos-project-august-2025-update).  Any level
#: but this one, and any ``operator``, is an account below an
#: administrator.  Up to 0.8.1 neither was read, and an operator was
#: every target's administrator.
_FULL_LEVEL = "admin"

#: ``system host-name <name>`` leaf (matched by path + this value regex).
_HOSTNAME_KEY = "host-name"

#: VyOS bonding ``mode`` -> (canonical LAG mode, balancing)
#: (netcanon.migration._bonds).  A mode not listed is read as a static
#: aggregate that hashes.
_VYOS_BOND_MODE_TO_CANONICAL = {
    "802.3ad": ("active", "hash"),
    "active-backup": ("active-backup", "hash"),
    "transmit-load-balance": ("active-backup", "transmit-load-balance"),
    "adaptive-load-balance": ("active-backup", "adaptive-load-balance"),
    "round-robin": ("static", "round-robin"),
    "xor-hash": ("static", "hash"),
    "broadcast": ("static", "broadcast"),
}

#: Interface block types that materialise a :class:`CanonicalInterface`
#: in Phase 1 (``bonding`` is deferred to the LAG phase).  A ``tunnel``
#: is one where its encapsulation is one the tree holds (``tunnels.py``).
_IFACE_BLOCK_TYPES = frozenset({"ethernet", "loopback", "dummy", "tunnel"})

#: The words of the nodes at the top of a VyOS configuration: those the
#: committed VyOS inputs have (``firewall``, ``interfaces``, ``nat``,
#: ``protocols``, ``qos``, ``service``, ``system``, ``vrf``), and those
#: a ``set`` line of VyOS's own configuration guide begins with
#: (``container``, ``high-availability``, ``load-balancing``,
#: ``nat64``, ``nat66``, ``pki``, ``policy``, ``traffic-policy``, and
#: 1.3's ``zone-policy``).  A node at the top whose word is not here is
#: counted in a row that shows none of its text
#: (:func:`.._tier3_detection.no_node_row`): any text that is not a
#: config can hold ``word {``, and a row shows a path, never what was
#: pasted.  A word missing here costs a row its name, never the row.
#: A node the Tier-3 detector takes (``vpn``) has its row whether or
#: not its word is here.
_ROOTS = frozenset({
    "container", "firewall", "high-availability", "interfaces",
    "load-balancing", "nat", "nat64", "nat66", "pki", "policy",
    "protocols", "qos", "service", "system", "traffic-policy", "vrf",
    "zone-policy",
})

#: The nodes in the top two levels that a reader of :func:`parse_intent`
#: takes, as their two words: no row of :func:`unread_node_rows` is
#: given for one.  What such a node holds that its reader does not take
#: is not reached by those rows (its RADIUS and TACACS+ servers have
#: rows of their own, :mod:`.login_servers`; not a setting of
#: an ``interfaces ethernet`` node that is not read).
_READ_PATHS = frozenset({
    ("system", "host-name"),
    ("system", "time-zone"),
    ("system", "domain-name"),
    ("system", "name-server"),
    ("system", "login"),
    ("system", "ntp"),
    ("service", "snmp"),
    ("service", "ntp"),
    *(("interfaces", kind) for kind in (*_IFACE_BLOCK_TYPES, "bonding", "vxlan")),
    ("protocols", "static"),
    ("vrf", "name"),
})

#: A word of a node's path as a row shows it (``syslog``,
#: ``high-availability``, ``router-advert``): a letter or a digit, then
#: letters, digits, ``_``, ``+`` and hyphens, 64 characters at most.  A
#: word of another shape -- a quoted value -- is not shown, and the row
#: is the word above it.  Anchored at both ends.
_NODE_WORD_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_+-]{0,63}\Z")

#: The nodes and settings of ``service snmp v3`` a reader of this parser
#: takes.  Any other is a row of its path (``service snmp v3 group``,
#: ``service snmp v3 view``): the tree holds a user's group by its name
#: and has no form for the group -- its ``mode``, ``seclevel`` and the
#: ``view`` it reads -- nor for a view and its OIDs (VyOS documentation,
#: "SNMP", ``service snmp v3 group`` and ``view``).  Up to 0.8.2 they
#: were left out with no row.
_V3_READ = frozenset({"engineid", "user", "trap-target"})

#: What a node at the top is to :func:`parse_intent`: a Tier-3 section
#: (its row is :func:`.._tier3_detection.vyos_section_row`'s), one of
#: :data:`_ROOTS` (each node under it that no reader takes is a row),
#: or a node whose word the parser does not know (its lines are
#: counted).
_DETECTORS, _KNOWN, _UNKNOWN = "detector's", "known", "unknown"


def _v3_group_or_view(
    groups: V3Groups,
    stack: list[tuple[str, str]],
    key: str,
    value: str,
    *,
    opened: bool,
) -> None:
    """Read a line under ``service snmp v3 group <g>`` or ``service snmp
    v3 view <v>`` into *groups* (:class:`.._helpers.V3Groups`).

    A group reads one view (``view <v>``, which the commit requires),
    with ``mode ro | rw`` and ``seclevel``; a view is ``oid <oid>``
    nodes, each with ``exclude <oid>`` subtrees taken out of it
    (VyOS documentation, "SNMP").  A group's ``mode`` and ``seclevel``
    restrict nothing of what it reads: ``mode rw`` writes the view as
    well, and ``seclevel`` is the level of the group's one entry.  Any
    other statement of a group is one this reader does not read, and of
    a view the same.

    Args:
        groups: Where what is read goes.
        stack: The nodes open, the one the line opens among them where
            it opens one.
        key: The line's first word (a node's word where it opens one).
        value: The rest of it (a node's name).
        opened: Whether the line opens a node.
    """
    # The nodes above the line, read where they are: a copy of the
    # stack for each line is the square of a run of open nodes.
    depth = len(stack) - 1 if opened else len(stack)
    if (
        depth < 4 or stack[0][0] != "service"
        or stack[1][0] != "snmp" or stack[2][0] != "v3"
    ):
        return
    kind, name = stack[3]
    if not name:
        return
    if kind == "group":
        if depth == 4 and not opened and key == "view" and value:
            groups.group(name, ["read", value])
        elif depth == 4 and not opened and key == "mode" and value in ("ro", "rw"):
            if value == "rw":
                groups.writes(name)
        elif depth == 4 and not opened and key == "seclevel" and value in ("auth", "priv"):
            groups.at_level(name, "", value)
        else:
            groups.other(name)
    elif kind == "view":
        if depth == 4 and key == "oid" and value:
            groups.view(name, [value, "included"])
        elif (
            depth == 5 and stack[4][0] == "oid" and not opened
            and key == "exclude" and value
        ):
            groups.view(name, [value, "excluded"])
        else:
            groups.unread_view(name)


def _root_kind(word: str) -> str:
    """What the node at the top whose word is *word* is
    (:data:`_DETECTORS`, :data:`_KNOWN` or :data:`_UNKNOWN`)."""
    if vyos_section_row((word,)) is not None:
        return _DETECTORS
    return _KNOWN if word in _ROOTS else _UNKNOWN


def _set_lines_in_no_node(raw: str) -> tuple[int, int]:
    """How many lines of a set-form text are in no node at the top the
    parser knows, and the number of the first (0 where there is none):
    a line that is no ``set`` line, and a ``set`` line whose path begins
    with a word that is not one of :data:`_ROOTS` and is no Tier-3
    section at the top.  A comment and an empty line are passed
    over, as :func:`_looks_like_setform` passes them over.

    Counted here, from the lines as they were written: the curly-brace
    text a set form becomes has its own line numbers, which are no
    line of what was pasted.
    """
    count = first = 0
    for number, line in ticked(enumerate(raw.splitlines(), start=1)):
        s = line.strip()
        if not s or s.startswith(("#", "//", "/*", "*")):
            continue
        if s.startswith("set "):
            words = s[4:].split()
            if words and (words[0] in _ROOTS or vyos_section_row(words[:1]) is not None):
                continue
        count += 1
        first = first or number
    return count, first


OPEN_QUOTE_MESSAGE = (
    "vyos: line {line} opens a quoted value that does not close on "
    "that line.  This parser reads the set form a statement a line, "
    "so it cannot tell where the value ends, and it does not read the "
    "text.  Paste the output of `show configuration commands`, each "
    "statement on a line of its own, or the contents of "
    "/config/config.boot."
)


def _first_open_quote(raw: str) -> int:
    """The number of the first ``set`` line of a set-form text that
    opens a quoted value and does not close it, or 0 where none does.

    The set form is read a statement a line
    (:func:`_setform_to_brace`).  Read on, the lines after such a
    line were statements of their own, and text of the value shaped
    like a statement was configuration: an account, say.  A value
    opened by a word that begins with ``'`` or ``"`` is closed by a
    word that ends with that quote, as :func:`_unquote` reads one,
    so that ``'Bob's link'`` is one value.
    """
    for number, line in ticked(enumerate(raw.splitlines(), start=1)):
        s = line.strip()
        if not s.startswith("set ") or ("'" not in s and '"' not in s):
            continue
        quote = ""
        for word in s[4:].split():
            if quote:
                if word.endswith(quote):
                    quote = ""
            elif word[0] in "'\"" and not (len(word) > 1 and word.endswith(word[0])):
                quote = word[0]
        if quote:
            return number
    return 0


def _unquote(value: str) -> str:
    """Strip a single surrounding pair of matching ``'`` or ``"`` quotes.

    VyOS 1.4+ quotes leaf values; older configs leave them bare.  The
    canonical value is the unquoted text either way (so a quoted-vs-bare
    difference never registers as round-trip drift)."""
    v = value.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
        return v[1:-1]
    return v


#: VyOS OS release from the trailing ``// Release version:`` comment
#: block, e.g. ``// Release version: 1.4-rolling-202307070317`` → the
#: whole token.  This is the ACTUAL firmware version — deliberately NOT
#: the ``// vyos-config-version: "..."`` line, which is a config-schema
#: migration marker, not the OS release (matching "Release version"
#: literally excludes it).
_VERSION_RE = re.compile(r"//[^\S\n]+Release[^\S\n]+version:[^\S\n]+(\S+)", re.MULTILINE)


def _extract_version(raw: str) -> str:
    """Return the VyOS release from the trailing ``// Release version:``
    comment.

    Stored as :attr:`CanonicalIntent.source_version` (metadata).  On a
    same-vendor render the device's own release is echoed into the
    ``// Release version`` trailer (#297); the ``// vyos-config-version``
    component vector is never touched.  Returns ``""`` when the trailing
    comment block is absent.
    """
    m = _VERSION_RE.search(raw)
    return m.group(1) if m else ""


def _community_access(word: str) -> tuple[bool | None, str]:
    """What an SNMP community's ``authorization <word>`` says of it,
    for :meth:`.._helpers.Communities.state`: ``ro`` reads, ``rw``
    writes as well (VyOS, SNMP), and any other word is not read.  The
    word may be in the quotes ``show configuration commands`` puts
    round a value (a block of the set form keeps them)."""
    access = {"ro": False, "rw": True}.get(_unquote(word.strip()).lower())
    return access, "" if access is not None else RESTRICTED


_Network = ipaddress.IPv4Network | ipaddress.IPv6Network

#: The blocks a community holds that the parser reads, as the set form
#: makes them: ``authorization ro`` is a block holding ``ro``, and
#: ``network <prefix>`` and ``client <address>`` blocks holding the
#: value.
_COMMUNITY_BLOCKS = frozenset({("authorization", ""), ("network", ""), ("client", "")})

#: The networks that are every host: a list that holds both answers
#: any manager, and is no list.
_EVERY_HOST = frozenset({
    ipaddress.ip_network("0.0.0.0/0"), ipaddress.ip_network("::/0"),
})


def _community_clients(
    networks: set[_Network], hosts: set[_Network],
) -> tuple[str, list[str] | None]:
    """What a community's ``network`` (*networks*) and ``client``
    (*hosts*) entries say of it, for
    :meth:`.._helpers.Communities.state`: why it is not read (``""``
    where it is), and its list.

    The community answers a manager in any of them: VyOS states a
    community's ``client`` as an address "allowed to contact system" and
    its ``network`` as a "Subnet of SNMP client(s) allowed to contact
    system" (VyOS, SNMP:
    https://docs.vyos.io/en/latest/configuration/service/snmp.html), and
    each is a line of its own of ``snmpd.conf``.  So the list is every
    entry, IPv4 first, each in address order and once, host bits
    cleared as the other parsers clear them; and where it holds both
    ``0.0.0.0/0`` and ``::/0`` it is every host (``None``).  ``0.0.0.0/0``
    alone is an IPv4 list: no IPv6 manager is answered.

    A community with ``client`` entries and no ``network`` is not read:
    from VyOS 1.4 ``network`` has a default of every address (vyos-1x,
    ``interface-definitions/service_snmp.xml.in``), so such a community
    answers every host there, and what VyOS 1.3 did with it is not
    established -- whichever list were taken, the other release would
    answer otherwise.
    """
    if not networks:
        return RESTRICTED, None
    every = networks | hosts
    if _EVERY_HOST.issubset(every):
        return "", None
    return "", [str(n) for n in sorted(every, key=lambda n: (n.version, n))]


def _split_header(header: str) -> tuple[str, str]:
    """Split a block header ``"ethernet eth0"`` into ``("ethernet",
    "eth0")``; a single-token header ``"static"`` into ``("static",
    "")``.  The arg keeps any internal spaces (rare, but e.g. a quoted
    description block — not used in v1).

    The arg is the name the header gives, without the quotes it may be
    written in (:func:`_unquote`): ``server '192.0.2.1'`` names the
    server ``192.0.2.1``.  The VyOS CLI takes a quoted value anywhere a
    value goes, and a set line whose tag value is quoted becomes such a
    header; up to 0.7.7 the quotes were kept, and an NTP server, a user
    or a VRF written so came out on every target with its quotes.
    """
    parts = header.split(None, 1)
    if not parts:
        return ("", "")
    return (parts[0], _unquote(parts[1]) if len(parts) > 1 else "")


#: Why a community of an agent bound to a VRF is not read, as its row
#: of ``service snmp community`` says it.
_ANSWERED_IN_A_VRF = (
    "answered only in the VRF the SNMP agent runs in (service snmp vrf "
    "<name>): the tree holds no agent's VRF, and every output answers a "
    "community in the global table"
)


def _agent_elsewhere(vrf: str) -> bool:
    """Whether an SNMP agent bound to *vrf* (``service snmp vrf``,
    ``""`` where none is stated) runs outside the global table.
    ``default`` is the global table, as it is for NTP: vyos-1x's
    ``verify_vrf`` passes it over as the default VRF, where any other
    name must be a VRF of the device."""
    return vrf not in ("", "default")


def _agent_in_a_vrf_rows(hosts: int, users: int) -> list[str]:
    """The row for the trap targets and SNMPv3 users of an agent bound to
    a VRF other than ``default`` (``service snmp vrf <name>``).

    vyos-1x starts snmpd under ``ip vrf exec <name>``
    (``data/templates/snmp/override.conf.j2``), so the agent answers a
    user and sends a trap only in that VRF.  The tree holds no agent's
    VRF, and every output answers a user and sends a trap in the global
    table: read, each would be written where the source answers and
    sends nothing.  The row counts them, and never names the VRF.  The
    agent is in force on the source, so the row is a section.

    Args:
        hosts: How many trap targets (v1/v2c and SNMPv3) are not read.
        users: How many SNMPv3 users are not read.
    """
    if not (hosts or users):
        return []
    return [
        f"service snmp vrf: {hosts} trap target(s) and {users} SNMPv3 "
        "user(s) of an SNMP agent that runs in a VRF (vrf <name>): the tree "
        "holds no agent's VRF, and every output answers a user and sends a "
        "trap in the global table; not translated"
    ]


def _in_v3_target(stack: list[tuple[str, str]]) -> bool:
    """Whether the node open at the top of *stack* is a ``service snmp v3
    trap-target <address>``, or a node in one (:mod:`.snmp_targets`)."""
    return (
        len(stack) >= 4
        and stack[0][0] == "service" and stack[1][0] == "snmp"
        and stack[2][0] == "v3" and stack[3][0] == "trap-target"
        and bool(stack[3][1])
    )


def _v3_target_under(stack: list[tuple[str, str]], *, below: int) -> tuple[str, ...] | None:
    """The words of the nodes open in a trap target on *stack*, leaving
    out the top *below* of them (``1`` for a node that has just opened),
    or ``None`` where they are more than two.

    No statement the reader reads is deeper than two (``protocol udp``),
    and the path is not walked past that, so that a text nested deep in
    one target costs each line no more than the shallow one does.
    """
    depth = len(stack) - 4 - below
    if depth > 2:
        return None
    return tuple(word for word, _ in stack[4:4 + depth])


def _is_v6(addr: str) -> bool:
    """True iff *addr* (the host part of a CIDR) looks like IPv6."""
    return ":" in addr


# ---------------------------------------------------------------------------
# set-form → curly-brace normalisation
# ---------------------------------------------------------------------------
#
# VyOS accepts two interchangeable text grammars for the same config:
#
#   * **curly-brace** ``config.boot`` — the native on-disk backup, parsed
#     directly by the brace-stack walker in :func:`parse_intent`.
#   * **set-form** — the output of ``show configuration commands`` (a flat
#     sequence of ``set <space-separated path> [value]`` lines).
#
# Rather than duplicate the walker's dispatch, set-form is *converted to
# the equivalent curly-brace text* up front and then handed to the SAME
# walker (mirroring how the ``juniper_junos`` codec converts block-form to
# set-form ahead of its set-parser).  The walker — and every phase of its
# dispatch — is therefore untouched.
#
# The conversion needs to know, per path token, whether it is a *tag node*
# (consumes the next token as an identifier → a two-token brace header like
# ``ethernet eth0``) or a *leaf* (terminal — the remainder of the line is
# its value).  Anything else is treated as a plain single-token container.
# These two tables are kept in sync with the block-open / leaf dispatch in
# :func:`parse_intent`; unknown keywords default to "container" so Tier-3
# blocks (``set firewall …`` / ``set nat …`` / ``set protocols bgp …``)
# still nest under a recognisable top-level header for the Tier-3 banner
# detector (they parse-and-ignore in the walker regardless).

#: Keywords that consume the FOLLOWING token as a node identifier (a
#: two-token brace header ``"<kw> <id>"``).  ``vrf`` is handled separately
#: (it is a container only in the ``vrf name <X>`` bigram — see
#: :func:`_chunk_setline`).
_SETFORM_TAG_NODES = frozenset({
    "ethernet", "loopback", "dummy", "bonding", "vxlan", "bridge",
    "wireguard", "tunnel", "vti", "pppoe", "geneve", "vif",
    # ``vif-s <id> { vif-c <id> { ... } }``, as VyOS prints a QinQ
    # block: read as containers, a set-form ``vif-s`` was a block with
    # no id, and its row could not say which.
    "vif-s", "vif-c",
    "route", "route6", "next-hop",
    # VyOS 1.3's interface route, ``interface-route <CIDR>
    # next-hop-interface <name>``.
    "interface-route", "interface-route6", "next-hop-interface",
    "name",            # `vrf name <X>` (and Tier-3 `firewall name <X>`)
    # ``firewall in ipv6-name <X>`` of an interface: read as a
    # container, the name was a node of its own.
    "ipv6-name",
    "community", "user", "server", "interface",
    # ``service snmp trap-target <address>``: read as a container, the
    # address was a block of its own, and no trap target was read.
    "trap-target",
    # ``interfaces vxlan <name> vlan-to-vni <vlan> vni <vni>``, a single
    # VXLAN device's map (VyOS 1.4 and later): read as a container, the
    # VLAN was a node of its own.
    "vlan-to-vni",
})

#: Terminal keywords — the remainder of the ``set`` line is the leaf value
#: (or empty for a bare flag like ``disable``).  Kept in sync with the leaf
#: dispatch in :func:`parse_intent`.
_SETFORM_LEAVES = frozenset({
    "host-name", "address", "description", "disable", "mtu", "hw-id", "mac",
    # A tunnel's ``encapsulation <kind>``: read as a container, the
    # kind was a node of its own.
    "encapsulation",
    "distance", "mode", "bond-group",
    "encrypted-password", "plaintext-password", "encrypted-key", "type",
    "vni", "group", "remote", "source-address", "source-interface",
    "link", "dev", "port", "table",
    "location", "contact", "engineid",
    # ``system name-server <address>`` and ``system domain-name
    # <name>``: read as containers, a set form's DNS servers and domain
    # were blocks named by the value, and were lost from every output.
    "name-server", "domain-name",
    # A static route's ``dhcp-interface <name>`` and an SRv6 next
    # hop's ``segments <list>``: each takes a value, and read as
    # containers they were blocks named by the value.
    "dhcp-interface", "segments",
    # ``system time-zone <name>``: read as a container, a set form's
    # zone was a block named by the value.
    "time-zone",
    # A bond's ``hash-policy <policy>``: read as a container, the
    # policy was a block named by the value, and no row said it.
    "hash-policy",
    # ``system login user <name> level operator``: read as a container,
    # the level was a block named by the value.
    "level",
    # ``ipv6 { address { autoconf } }`` of an interface, which newer
    # releases print ``autoconf { }``.
    "autoconf",
})


def _looks_like_setform(raw: str) -> bool:
    """True iff *raw* is VyOS set-form (the first meaningful line is a
    ``set `` command).  Curly-brace ``config.boot`` opens with a block
    header (``interfaces {`` / ``system {`` …), so this is a clean
    either/or — the two grammars are never interleaved in practice."""
    for line in ticked(raw.splitlines()):
        s = line.strip()
        if not s or s.startswith(("#", "//", "/*", "*")):
            continue
        return s.startswith("set ")
    return False


def _chunk_setline(tokens: list[str]) -> tuple[list[str], str | None]:
    """Split the tokens of a ``set`` line (after the leading ``set``) into
    the list of brace-header strings (the node path) and an optional leaf
    line (``"<key> <value...>"``).

    The context-sensitive cases are ``vrf`` and ``table``.  A top-level
    ``vrf name <X>`` declaration makes ``vrf`` a container (and
    ``name`` its tag node), whereas the per-interface ``vrf <name>``
    binding makes ``vrf`` a leaf; the ``vrf name`` bigram tells them
    apart.  ``table`` is a leaf (a VRF's ``table <N>``) except
    directly under ``protocols static``, where ``table <N>`` holds the
    routes of another routing table.

    The word after ``interfaces`` is a kind of interface, whatever it
    is, and the next one its name.  Read with the table alone, the
    name of a kind that is not in it (``wwan wwan0``) was a node of
    its own, and what the interface states stood one node too deep.

    Under ``service snmp v3``, ``group <g>`` and ``view <v>`` are nodes
    (``group`` is a leaf under a ``user``), a view's ``oid <o>`` is a
    node, and what follows a group or an OID is a leaf (``mode ro``,
    ``view <v>``, ``exclude <o>``), as VyOS prints them.  Read with the
    tables alone, ``group <g> view <v>`` was one leaf of ``v3`` and a
    view's OID a run of nodes with no name, so neither reached the
    reader of a group (:func:`_v3_group_or_view`).
    """
    headers: list[str] = []
    i, n = 0, len(tokens)
    while i < n:
        tok = tokens[i]
        under_v3 = headers[:3] == ["service", "snmp", "v3"]
        if under_v3 and len(headers) == 3 and tok in ("group", "view") and i + 1 < n:
            headers.append(f"{tok} {tokens[i + 1]}")
            i += 2
            continue
        if under_v3 and len(headers) == 4 and headers[3].startswith("group "):
            return headers, " ".join(tokens[i:])
        if (
            under_v3 and len(headers) == 4 and headers[3].startswith("view ")
            and tok == "oid" and i + 1 < n
        ):
            headers.append(f"oid {tokens[i + 1]}")
            i += 2
            continue
        if under_v3 and len(headers) == 5 and headers[3].startswith("view "):
            return headers, " ".join(tokens[i:])
        if tok == "vrf":
            if i + 1 < n and tokens[i + 1] == "name":
                headers.append("vrf")          # container; `name` follows
                i += 1
                continue
            if i == 0:
                # A setting of the ``vrf`` node at the top (``set vrf
                # bind-to-all``), which VyOS prints ``vrf { bind-to-all
                # }``.  Read as the per-interface binding, it was a
                # line at the top of the text, in no node.
                return ["vrf"], " ".join(tokens[1:]) or None
            return headers, " ".join(tokens[i:])   # per-interface leaf
        if (
            tok == "table" and i + 1 < n
            and headers[-2:] == ["protocols", "static"]
        ):
            headers.append(f"table {tokens[i + 1]}")
            i += 2
            continue
        if tok in _SETFORM_LEAVES:
            return headers, " ".join(tokens[i:])
        if (tok in _SETFORM_TAG_NODES or headers == ["interfaces"]) and i + 1 < n:
            headers.append(f"{tok} {tokens[i + 1]}")
            i += 2
            continue
        headers.append(tok)                    # container / unknown
        i += 1
    return headers, None


_LEAVES_KEY = "\x00leaves"

#: The deepest ``set`` path this reader takes.  A real one is a dozen
#: words.  Every level is a nested block in the brace text, indented
#: once more, so what one line becomes grows with the SQUARE of its
#: depth -- and past about a thousand levels the walk that writes the
#: blocks ran out of stack, which was an unexpected error where a
#: parse failure was meant.
_MAX_SET_DEPTH = 64


def _setform_to_brace(raw: str) -> str:
    """Convert VyOS set-form text to the equivalent curly-brace text.

    Idempotent on curly-brace input (returned unchanged), so this is safe
    to call unconditionally ahead of the brace-stack walker.  Non-``set``
    lines (blank / comment / a stray ``deactivate``) are skipped, matching
    the walker's parse-tolerance.
    """
    if not _looks_like_setform(raw):
        return raw

    root: dict = {}
    for line in ticked(raw.splitlines()):
        s = line.strip()
        if not s.startswith("set "):
            continue
        headers, leaf = _chunk_setline(s[4:].split())
        if len(headers) > _MAX_SET_DEPTH:
            raise ParseError(
                f"vyos: a set line is nested {len(headers)} levels deep; "
                f"the most this reader takes is {_MAX_SET_DEPTH}",
                snippet=s[:120],
            )
        node = root
        for h in headers:
            node = node.setdefault(h, {})
        if leaf is not None:
            node.setdefault(_LEAVES_KEY, []).append(leaf)

    return "\n".join(_serialise_brace(root, 0))


def _serialise_brace(node: dict, depth: int) -> list[str]:
    """Render a nested node dict (built by :func:`_setform_to_brace`) into
    indented VyOS curly-brace lines.  Leaves are emitted before child
    blocks; sibling order is irrelevant to the stack-based walker."""
    pad = "    " * depth
    out: list[str] = []
    # What this block writes of its own, counted before it is written:
    # a line for each leaf, and an opening and a closing line for each
    # block under it, every one of them indented this deep.
    charge(
        "text",
        sum(len(pad) + len(leaf) + 1 for leaf in node.get(_LEAVES_KEY, []))
        + sum(2 * len(pad) + len(header) + 5 for header in node if header != _LEAVES_KEY),
        what="characters of nested blocks written out from set lines",
    )
    for leaf in node.get(_LEAVES_KEY, []):
        out.append(f"{pad}{leaf}")
    for header, child in node.items():
        if header == _LEAVES_KEY:
            continue
        out.append(f"{pad}{header} {{")
        out.extend(_serialise_brace(child, depth + 1))
        out.append(f"{pad}}}")
    return out


def parse_intent(raw: str) -> CanonicalIntent:  # noqa: C901
    """Parse VyOS ``config.boot`` text into a :class:`CanonicalIntent`.

    The text may be the curly-brace form or the ``set`` form, which is
    converted once.  ``dropped_tier3_sections`` holds the Tier-3
    detector's rows, read from the curly-brace text, then the rows this
    parser makes: what it read and left out, the nodes in the top two
    levels no reader takes and the lines in no node it knows
    (``unread_node_rows``; a set form's lines are counted as they were
    written).

    Raises:
        ParseError: If the input is empty or looks like XML / JSON.
    """
    if not raw.strip():
        raise ParseError("vyos: empty input", snippet="")

    shape = detect_input_shape(raw)
    if shape is not None:
        raise ParseError(
            f"vyos: input looks like {shape.upper()}, not VyOS "
            f"config.  Paste the output of `show configuration` or the "
            f"contents of /config/config.boot.",
            snippet=raw.lstrip()[:120],
        )

    # Capture the OS release from the trailing "// Release version:"
    # comment on the ORIGINAL input, before the set→brace conversion (the
    # trailing comment block is a brace-form artifact and may not survive
    # conversion).
    _source_version = _extract_version(raw)

    # A set form's lines in no node are counted from the lines as they
    # were written, before it is converted (:func:`_set_lines_in_no_node`).
    in_set_lines = None
    if _looks_like_setform(raw):
        opened = _first_open_quote(raw)
        if opened:
            raise ParseError(
                OPEN_QUOTE_MESSAGE.format(line=opened),
                path=f"line {opened}", snippet="",
            )
        in_set_lines = _set_lines_in_no_node(raw)

    # Accept set-form (`show configuration commands`) by converting it to
    # the equivalent curly-brace text up front; idempotent on brace input.
    # A set form holds no comment once it is converted, and a line of it
    # can begin as one: ``allow 'show *'`` is blocks, one of them ``*'``.
    raw, comments = _setform_to_brace(raw), in_set_lines is None

    intent = CanonicalIntent(source_vendor="vyos", source_format="cli-vyos")
    intent.source_version = _source_version

    # Per-interface scratch keyed by canonical name (preserves first-seen
    # order via ``iface_order``).
    iface_scratch: dict[str, dict] = {}
    iface_order: list[str] = []
    static_routes: list[dict] = []
    cur_route: dict | None = None  # the route whose next-hop block is open
    route_depth = 0                # how deep that block is on the stack
    # The bonds that state which headers they hash on (``hash-policy``),
    # which the tree has no field for: a row.
    bonds_hashed: dict[str, None] = {}
    # The routes the tree has no form for, by kind, each once for
    # its VRF (or table) and destination.
    routes_not_held: dict[str, dict[tuple[str, str], None]] = {
        kind: {} for kind in _ROUTES_NOT_HELD
    }
    # Every route a block states, by VRF and destination: one that no
    # next hop follows is counted once the text is read.
    stated_routes: dict[tuple[str, str], None] = {}
    # ── Phase 2 scratch ──
    # name -> {"hash": str, "level": str, "operator": bool, "disabled": bool}
    users: dict[str, dict] = {}
    user_order: list[str] = []
    ntp_servers: list[str] = []
    # Each NTP server with the root of its service (``system`` on 1.3,
    # ``service`` from 1.4), and the VRF each service is bound to:
    # the ``vrf`` of a service may come after its servers.
    ntp_named: list[tuple[str, str]] = []
    ntp_vrf: dict[str, str] = {}
    lags: dict[str, dict] = {}        # bondN -> {"mode": str, "members": list}
    lag_order: list[str] = []
    # ── Phase 3 scratch ──
    snmp_seen = False                 # any `service snmp` content present
    # Each v1/v2c community with what its statements say; read after
    # the last line.
    communities = Communities(default=False)
    # Each community's ``network`` and ``client`` entries, each read as
    # a network; its list is made after the last line
    # (:func:`_community_clients`).
    community_networks: dict[str, set[_Network]] = {}
    community_hosts: dict[str, set[_Network]] = {}
    snmp_location = ""
    snmp_contact = ""
    # Each v1/v2c ``trap-target`` address, once, in the order met, with
    # the community its block names (``""`` where it names none).
    trap_hosts: dict[str, str] = {}
    # The ``port`` each ``trap-target`` states, by its address; a host
    # sent to a port other than 162 is left out after the last line.
    trap_ports: dict[str, str] = {}
    # The VRF the SNMP agent runs in (``service snmp vrf <name>``), or
    # ``""``; read after the last line, since it may follow what it binds.
    snmp_vrf = ""
    # Whether the agent listens on named addresses only.
    snmp_listens = False
    # Each SNMPv3 ``v3 trap-target``, read after the last line, when
    # every user is known (:mod:`.snmp_targets`).
    v3_targets = V3TrapTargets()
    # The view each ``v3 group`` reads, and what each ``v3 view`` holds:
    # a user whose group restricts it is left out after the last line
    # (:func:`_v3_group_or_view`).
    v3_groups = V3Groups()
    snmp_engine_id = ""               # config-wide v3 engineID (mapped per-user)
    v3_users: dict[str, dict] = {}    # name -> {auth/priv proto+pass, group}
    v3_user_order: list[str] = []
    vrfs: dict[str, dict] = {}        # vrf name -> {} (numeric table id dropped)
    vrf_order: list[str] = []
    # ── Phase 5 scratch ──
    vxlans: dict[str, dict] = {}      # vxlanN -> {vni, mcast, source, udp_port, flood, unread, disabled}
    # A tunnel's encapsulation, its two ends and what is not read of it.
    tunnels = Tunnels()
    vxlan_order: list[str] = []
    # A single VXLAN device's ``vlan-to-vni`` entries: the device, then
    # the VLAN as written, to the VNI as written (a VLAN set again is
    # one entry, its last VNI, as VyOS keeps one leaf).
    vlan_to_vni: dict[str, dict[str, str]] = {}

    stack: list[tuple[str, str]] = []
    once = Uniques()

    def _touch_user(name: str) -> dict:
        u = users.get(name)
        if u is None:
            u = {"hash": "", "level": "admin", "operator": False, "disabled": False}
            users[name] = u
            user_order.append(name)
        return u

    def _touch_lag(name: str) -> dict:
        lg = lags.get(name)
        if lg is None:
            # A bond with no ``mode`` line is 802.3ad: "The default
            # is 802.3ad" (VyOS bonding, 1.3 to current).
            lg = {"mode": "active", "balancing": "hash", "members": []}
            lags[name] = lg
            lag_order.append(name)
        return lg

    def _add_lag_member(bond: str, member: str) -> None:
        lg = _touch_lag(bond)
        if member:
            once.add(lg["members"], member)
        # Materialise the member iface + set its back-reference.
        _touch_iface(member, "ethernet")["lag_member_of"] = bond

    def _community_entry(community: str, key: str, value: str) -> None:
        """One ``network`` or ``client`` (*key*) of *community*; a
        value that is not an address or a network restricts it in a way
        the parser cannot say, and the community is left out."""
        try:
            network = ipaddress.ip_network(value.strip(), strict=False)
        except ValueError:
            communities.state(community, why=RESTRICTED)
            return
        held = community_networks if key == "network" else community_hosts
        held.setdefault(community, set()).add(network)

    def _touch_v3_user(name: str) -> dict:
        u = v3_users.get(name)
        if u is None:
            u = {
                "auth_proto": "", "auth_pass": "", "auth_kind": "",
                "priv_proto": "", "priv_pass": "", "priv_kind": "",
                "group": "",
            }
            v3_users[name] = u
            v3_user_order.append(name)
        return u

    def _touch_vrf(name: str) -> None:
        """Materialise a routing-instance from its authoritative ``vrf
        name <X>`` declaration only.  A per-interface ``vrf <X>`` binding
        NEVER calls this (it only stamps the interface scratch) — that is
        the phantom-instance guard: an interface referencing a VRF that
        was never declared does not conjure an empty instance."""
        if name not in vrfs:
            vrfs[name] = {}
            vrf_order.append(name)

    def _touch_vxlan(name: str) -> dict:
        vx = vxlans.get(name)
        if vx is None:
            vx = {
                "vni": None, "mcast": "", "source": "", "address": "",
                "udp_port": None, "flood": [],
                # The words of the settings not read (an address, an
                # MTU, a node such as ``parameters``), and whether the
                # device states ``disable``.
                "unread": {}, "disabled": False,
            }
            vxlans[name] = vx
            vxlan_order.append(name)
        return vx

    def _touch_iface(name: str, kind: str) -> dict:
        sc = iface_scratch.get(name)
        if sc is None:
            sc = {
                "name": name,
                "kind": kind,
                "description": "",
                "enabled": True,   # VyOS interfaces are UP by default
                "mtu": None,
                "ipv4": [],
                "ipv6": [],
                "dhcp_client": False,
                "dhcp_client_v6": "",
                "autoconf": False,
                "lag_member_of": None,
                "vrf": "",
            }
            iface_scratch[name] = sc
            iface_order.append(name)
        return sc

    def _current_iface(stk: list[tuple[str, str]]) -> dict | None:
        """Return the interface scratch for the current stack path, or
        None when the leaf isn't at an interface (or vif) level we model.
        """
        if len(stk) < 2 or stk[0][0] != "interfaces":
            return None
        typ, arg = stk[1]
        # A ``bonding bondN`` block is an L3-capable interface (it can
        # carry address / description / mtu); its ``mode`` / ``member``
        # are handled separately in the leaf / block-open dispatch.  It
        # takes a ``vif`` as an ethernet does: a unit of the LAG.
        if typ == "bonding" and arg and len(stk) == 2:
            return _touch_iface(arg, "bonding")
        if (typ not in _IFACE_BLOCK_TYPES and typ != "bonding") or not arg:
            return None
        if len(stk) == 2:
            return _touch_iface(arg, typ)
        if len(stk) == 3 and stk[2][0] == "vif" and stk[2][1] and typ != "tunnel":
            # A ``vif`` whose id is no VLAN id (``vif 0``) is not an
            # interface of the tree: its block is left out, and the
            # row made where it opens says so.
            vid = a_tag(stk[2][1])
            if vid is None:
                return None
            sc = _touch_iface(f"{arg}.{stk[2][1]}", "ethernet")
            # A VyOS ``vif <vid>`` IS the 802.1Q tag of a routed
            # sub-interface.  Record it on ``dot1q_vlan`` so cross-vendor
            # targets emit a valid encapsulation (e.g. Cisco IOS
            # ``encapsulation dot1Q <vid>``) instead of a tag-less — and
            # therefore invalid — sub-interface.  Same-vendor render is
            # unaffected: it reconstructs ``vif <vid>`` from the ``.<vid>``
            # name suffix, not from this field.
            sc["dot1q_vlan"] = vid
            return sc
        return None  # deeper nesting we don't model in v1

    # ``system name-server`` dedup (perf review P2): a ``seen`` set keeps the
    # per-line membership test O(1) instead of an O(N^2) growing-list scan.
    seen_dns_servers = set(intent.dns_servers)
    # Whether the last ``system time-zone`` states a zone in a form
    # that is not read (:mod:`netcanon.migration._time_zones`).
    zone_unread = False
    # The row of each ``vif-s`` block, and of each ``vif`` whose id
    # is no VLAN id, once each (the codec's ``parse()`` keeps them
    # beside the Tier-3 rows).
    vif_s_rows: dict[str, None] = {}
    # What no reader takes in the top two levels (``unread_node_rows``):
    # the path of each such node or setting, and the lines in no node
    # the parser knows, with the first of them.
    unread_paths: dict[tuple[str, ...], None] = {}
    in_no_node = 0
    first_in_no_node = 0
    # What the node open at the top is (:func:`_root_kind`).
    root_kind = _KNOWN
    # The Tier-3 sections met, by their rows (vyos_section_row): a node
    # is one by its place in the tree, never by its indentation.
    sections: dict[str, None] = {}

    def _section(word: str) -> str | None:
        """The Tier-3 row of *word*, a node or a setting of the node open
        at the top of :data:`stack`, if it is a section (and note it)."""
        if len(stack) >= VYOS_SECTION_DEPTH:
            return None  # no section is deeper than a VRF's protocol
        row = vyos_section_row([*(node[0] for node in ticked(stack)), word])
        if row is not None:
            sections[row] = None
        return row

    uses = FiltersInUse()
    chains = VyosBaseChains()
    bridges = VyosBridges()
    login_servers = LoginServers()
    made = MadeAddresses()
    others = OtherInterfaces((*_IFACE_BLOCK_TYPES, "bonding", "bridge", "vxlan"))

    def _use(key: str, value: str) -> None:
        """Note the firewall name that the setting *key* *value* of the
        node open at the top puts in use (a node in the set form, where
        ``name`` takes the word after it)."""
        if len(stack) <= VYOS_USE_DEPTH:
            path = [_unquote(word) for node in ticked(stack) for word in node if word]
            use = vyos_filter_in_use(path, key, _unquote(value))
            if use is not None:
                uses.add(*use[:3], box=use[3])
            chains.note([word for word in (*path, _unquote(key), _unquote(value)) if word])

    def _note(word: str) -> None:
        """Note *word*, a node or a setting of the node open at the top,
        as a path no reader takes -- unless a reader takes it or it is a
        Tier-3 section."""
        root = stack[0][0]
        if (root, word) in _READ_PATHS or vyos_section_row((root, word)) is not None:
            return
        unread_paths[(root, word) if _NODE_WORD_RE.match(word) else (root,)] = None

    def _note_v3(word: str) -> None:
        """Note *word*, a node or a setting of ``service snmp v3``, as a
        path no reader takes, unless one does (:data:`_V3_READ`)."""
        if word in _V3_READ:
            return
        path = ("service", "snmp", "v3")
        unread_paths[(*path, word) if _NODE_WORD_RE.match(word) else path] = None

    def _in_v3(depth: int) -> bool:
        """Whether the node open at *depth* of :data:`stack` is ``service
        snmp v3``."""
        return (
            len(stack) == depth and stack[0][0] == "service"
            and stack[1][0] == "snmp" and stack[2][0] == "v3"
        )

    for number, raw_line in ticked(enumerate(raw.splitlines(), start=1)):
        line = raw_line.strip()
        if not line or (comments and line.startswith(("//", "/*", "*"))):
            continue

        # A node with nothing under it, printed on one line (``server
        # time1.vyos.net { }``): a block that opens and closes at once,
        # or -- where its one word is a leaf -- that leaf with no value.
        closes_at_once = False
        if line.endswith("}") and line != "}":
            opened = line[:-1].rstrip()
            if opened.endswith("{"):
                head = opened[:-1].rstrip()
                if not head:
                    continue
                if " " not in head and head in _SETFORM_LEAVES:
                    line = head
                else:
                    line = f"{head} {{"
                    closes_at_once = True

        if line == "}":
            if stack:
                stack.pop()
                if len(stack) < route_depth:
                    cur_route, route_depth = None, 0
            continue

        if line.endswith("{"):
            header = line[:-1].strip()
            node = _split_header(header)
            _section(node[0])
            _use(node[0], node[1])
            bridges.node(stack, node[0], _unquote(node[1]))
            others.node(stack, node[0], node[1])
            stack.append(node)
            # A node at the top says what the nodes under it are; one
            # under a node the parser knows is a path, unless it is read
            # or is a Tier-3 section.
            if len(stack) == 1:
                root_kind = _root_kind(node[0])
            elif len(stack) == 2 and root_kind == _KNOWN:
                _note(node[0])
            if root_kind == _UNKNOWN:
                in_no_node += 1
                first_in_no_node = first_in_no_node or number
            # A node of ``service snmp v3`` no reader takes (a group, a
            # view) is a path.
            if _in_v3(4):
                _note_v3(node[0])
            _v3_group_or_view(v3_groups, stack, node[0], node[1], opened=True)
            # Materialise an interface stub on block-open so an empty
            # interface (no leaves) still round-trips.  ``bonding bondN``
            # is L3-capable AND declares a LAG.
            if node[0] in ("vif", "bonding") or node[0] in _IFACE_BLOCK_TYPES:
                _current_iface(stack)
                if node[0] == "bonding" and node[1]:
                    _touch_lag(node[1])
                # ``vif 0`` is a block VyOS takes, and 0 is no VLAN
                # id: a frame of VID 0 carries a priority and no VLAN
                # (IEEE 802.1Q).  Read as tag 0 it was written so onto
                # every target that writes a tag.  The tree's tag is
                # 1 to 4094, so the block is left out, as the IOS-XE,
                # IOS XR, EOS and Junos parsers leave such a
                # sub-interface out.
                if (
                    node[0] == "vif"
                    and len(stack) == 3
                    and stack[0][0] == "interfaces"
                    and stack[1][1]
                    and node[1]
                    and a_tag(node[1]) is None
                ):
                    vif_s_rows[unread_tags_row(
                        f"interfaces {stack[1][0]} {stack[1][1]}",
                        f"vif {node[1]}",
                    )] = None
            login_servers.node(stack)
            # A node in a tunnel (``parameters``, ``ip``): nothing in it
            # is read, and the tunnel's row says so.
            if (
                len(stack) == 3
                and stack[0][0] == "interfaces" and stack[1][0] == "tunnel"
                and stack[1][1]
            ):
                tunnels.node(stack[1][1], node[0])
            # A node in a VXLAN device other than its map
            # (``parameters``, ``ip``, ``ipv6``): nothing in it is read,
            # and the device's row says so.
            elif (
                len(stack) == 3
                and stack[0][0] == "interfaces" and stack[1][0] == "vxlan"
                and stack[1][1] and node[0] != "vlan-to-vni"
            ):
                _touch_vxlan(stack[1][1])["unread"][_shown_word(node[0])] = None
            # ``vif-s <id>`` is a service VLAN, its ``vif-c <id>`` blocks
            # the sub-interfaces inside it, and the S-tag "uses the
            # Ethertype 0x88a8 by default" (VyOS, "QinQ (802.1ad)"): an
            # 802.1ad tag, which the tree has no form for.  Not read, the
            # block and its addresses were gone with nothing said, in
            # jobs that said ``completed``.  It is not translated, and a
            # row says so.
            elif (
                node[0] == "vif-s"
                and len(stack) == 3
                and stack[0][0] == "interfaces"
            ):
                vif_s_rows[
                    f"interfaces {stack[1][0]} {stack[1][1]} vif-s {node[1]}: "
                    f"an 802.1ad service VLAN; it and its vif-c "
                    f"sub-interfaces are not translated"
                ] = None
            # A ``user <name>`` block under ``system { login { ... } }``.
            elif (
                node[0] == "user" and node[1]
                and len(stack) == 3
                and stack[0][0] == "system"
                and stack[1][0] == "login"
            ):
                _touch_user(node[1])
            # ``operator { group <g> }`` of a user: it may run what the
            # groups allow and configure nothing (:data:`_FULL_LEVEL`).
            elif (
                node[0] == "operator"
                and len(stack) == 4
                and stack[0][0] == "system" and stack[1][0] == "login"
                and stack[2][0] == "user"
            ):
                _touch_user(stack[2][1])["operator"] = True
            # A bond member written as a block,
            # ``interfaces / bonding bondN / member / interface ethN { }``:
            # the form this renderer wrote before it wrote VyOS's own
            # (the bare leaf, read below), and the shape the set form
            # becomes here, where ``interface`` is a tag node -- with the
            # quotes ``show configuration commands`` puts round a leaf's
            # value, which are no part of the name.
            elif (
                node[0] == "interface" and node[1]
                and len(stack) == 4
                and stack[0][0] == "interfaces"
                and stack[1][0] == "bonding"
                and stack[2][0] == "member"
            ):
                _add_lag_member(stack[1][1], _unquote(node[1]))
            # ── Phase 5: an ``interfaces vxlan vxlanN`` netdev (one VNI
            # per netdev — NOT a generic L3 interface; handled separately
            # from ``_current_iface``).
            elif (
                node[0] == "vxlan" and node[1]
                and len(stack) == 2
                and stack[0][0] == "interfaces"
            ):
                _touch_vxlan(node[1])
            # ── Phase 3: a ``vrf { name <X> { ... } }`` routing instance,
            # materialised from this authoritative declaration only.
            elif (
                node[0] == "name" and node[1]
                and len(stack) == 2
                and stack[0][0] == "vrf"
            ):
                _touch_vrf(node[1])
            # ── Phase 3: the ``service { snmp { ... } }`` block.
            elif (
                node[0] == "snmp"
                and len(stack) == 2
                and stack[0][0] == "service"
            ):
                snmp_seen = True
            # ``snmp { listen-address <address> { port <n> } }``, the
            # brace form; the set form writes ``listen-address`` as a
            # block that holds the address.
            elif (
                node[0] == "listen-address"
                and len(stack) == 3
                and stack[0][0] == "service" and stack[1][0] == "snmp"
            ):
                snmp_listens = True
            # ── Phase 3: ``snmp { community <name> { ... } }`` (v1/v2c),
            # read-only unless its ``authorization`` is ``rw``; the
            # networks and hosts it answers are its ``network`` and
            # ``client`` entries (VyOS, SNMP), made into its list after
            # the last line (:func:`_community_clients`).
            elif (
                node[0] == "community" and node[1]
                and len(stack) == 3
                and stack[0][0] == "service" and stack[1][0] == "snmp"
            ):
                snmp_seen = True
                communities.state(node[1])
            # A block under a community: the set form writes
            # ``authorization ro`` as a block holding ``ro``, and
            # ``network <prefix>`` as a block holding the prefix.
            elif (
                len(stack) == 4
                and stack[0][0] == "service" and stack[1][0] == "snmp"
                and stack[2][0] == "community" and stack[2][1]
            ):
                if node not in _COMMUNITY_BLOCKS:
                    communities.state(stack[2][1], why=RESTRICTED)
            elif (
                len(stack) == 5
                and stack[0][0] == "service" and stack[1][0] == "snmp"
                and stack[2][0] == "community" and stack[2][1]
                and stack[3] in _COMMUNITY_BLOCKS
            ):
                if stack[3][0] == "authorization":
                    communities.state(stack[2][1], *_community_access(node[0]))
                else:
                    _community_entry(stack[2][1], stack[3][0], _unquote(node[0]))
            # ``snmp { trap-target <address> { community <c> } }``: a
            # host sent v1/v2c traps, with its own community (read below:
            # a leaf in the brace form, a node in the set form), and no
            # host where its ``port`` (a leaf, read below) is not 162.
            # ``v3 { trap-target }`` is a level deeper, and is not this.
            elif (
                node[0] == "trap-target" and node[1]
                and len(stack) == 3
                and stack[0][0] == "service" and stack[1][0] == "snmp"
            ):
                snmp_seen = True
                trap_hosts.setdefault(node[1], "")
            # ``set service snmp trap-target <address> community <c>``:
            # ``community`` is a tag node of the set form, so the host's
            # community arrives as a node under its trap target.
            elif (
                node[0] == "community" and node[1]
                and len(stack) == 4
                and stack[0][0] == "service" and stack[1][0] == "snmp"
                and stack[2][0] == "trap-target" and stack[2][1]
            ):
                trap_hosts[stack[2][1]] = node[1]
            # ``service snmp v3 trap-target <address>``, and each node in
            # it: a host sent SNMPv3 notifications, or a row
            # (:mod:`.snmp_targets`).
            elif _in_v3_target(stack):
                snmp_seen = True
                if len(stack) == 4:
                    v3_targets.target(node[1])
                else:
                    v3_targets.node(
                        stack[3][1], _v3_target_under(stack, below=1), node[0], node[1],
                    )
            # ── Phase 3: an SNMP v3 ``user <name>`` block (distinct from
            # the ``system login user`` block above — guarded by path).
            elif (
                node[0] == "user" and node[1]
                and len(stack) == 4
                and stack[0][0] == "service" and stack[1][0] == "snmp"
                and stack[2][0] == "v3"
            ):
                snmp_seen = True
                _touch_v3_user(node[1])
            # ── Phase 5: NTP server in BLOCK form
            # (``system``/``service`` / ``ntp`` / ``server <host> { ... }``).
            # VyOS 1.4-rolling (mid-2023+) writes NTP servers as blocks; the
            # older bare-leaf ``server <host>`` form is handled in the leaf
            # dispatch below.  Both yield the same canonical host list.
            elif (
                node[0] == "server" and node[1]
                and len(stack) == 3
                and stack[0][0] in ("system", "service")
                and stack[1][0] == "ntp"
            ):
                ntp_named.append((stack[0][0], node[1]))
            # ``next-hop <address> interface <name>`` as the set form
            # becomes it, ``interface`` being a tag node there: the
            # interface the open next hop names.
            elif (
                node[0] == "interface" and node[1]
                and cur_route is not None
                and len(stack) == route_depth + 1
                and stack[-2][0] == "next-hop"
            ):
                cur_route["interface"] = _unquote(node[1])
            # A block under ``static route`` that opens one of its next
            # hops creates a route.
            elif node[0] in _HOP_FRAMES:
                opened = _open_route(stack, static_routes)
                if opened is not None:
                    cur_route, route_depth = opened, len(stack)
            # A route; a route of another table, and a ``reject`` route.
            _note_a_route(stack, stated_routes)
            if _table_route(stack) is not None:
                routes_not_held["table"][_table_route(stack)] = None
            elif node[0] == "reject" and _route_frame(stack[:-1]) is not None:
                routes_not_held["reject"][_route_frame(stack[:-1])] = None
            if closes_at_once:
                stack.pop()
                if len(stack) < route_depth:
                    cur_route, route_depth = None, 0
            continue

        # ── Leaf line: "<key> <value...>" or bare "<key>" ──
        key, _, rest = line.partition(" ")
        value = _unquote(rest) if rest else ""

        # A line at the top that opens no node is in none; a setting of
        # a node at the top is a path, unless it is read.  A setting can
        # be a section with nothing under it (``protocols { rip }``).
        _section(key)
        _use(key, value)
        bridges.node(stack, key, value)
        others.node(stack, key, value)
        if not stack or root_kind == _UNKNOWN:
            in_no_node += 1
            first_in_no_node = first_in_no_node or number
        elif len(stack) == 1 and root_kind == _KNOWN:
            _note(key)
        elif _in_v3(3):
            _note_v3(key)
        _v3_group_or_view(v3_groups, stack, key, value, opened=False)

        # A leaf of an SNMPv3 trap target (:mod:`.snmp_targets`).
        if _in_v3_target(stack):
            v3_targets.leaf(stack[3][1], _v3_target_under(stack, below=0), key, value)
            continue

        # system host-name
        if (
            len(stack) == 1
            and stack[0][0] == "system"
            and key == _HOSTNAME_KEY
            and value
        ):
            intent.hostname = value
            continue

        # system time-zone: a name of the tz database
        # (:mod:`netcanon.migration._time_zones`); the last one wins.
        if (
            len(stack) == 1
            and stack[0][0] == "system"
            and key == "time-zone"
            and value
        ):
            zone = zone_name(value)
            intent.timezone = zone or ""
            zone_unread = zone is None
            continue

        # system domain-name (single scalar).  PATH-GUARDED to the top-level
        # ``system {}`` block (stack depth 1) — a dhcp-server subnet's
        # ``domain-name`` leaf lives deeper and feeds CanonicalDHCPPool, NOT
        # this system scalar (promotion #12).
        if (
            len(stack) == 1
            and stack[0][0] == "system"
            and key == "domain-name"
            and value
        ):
            intent.domain = value
            continue

        # system name-server (multi-value), same system-level path-guard.
        # ``name-server eth0`` is legal VyOS ("use eth0's DHCP-obtained
        # resolvers") but not a real server — skip any non-IP value so a
        # cross-vendor target never renders an invalid ``ip name-server eth0``.
        if (
            len(stack) == 1
            and stack[0][0] == "system"
            and key == "name-server"
            and value
        ):
            try:
                ipaddress.ip_address(value)
            except ValueError:
                continue
            if value not in seen_dns_servers:
                seen_dns_servers.add(value)
                intent.dns_servers.append(value)
            continue

        # ``vrf <name>`` under a next hop: the VRF the next hop is
        # looked up in (``next-hop <address> vrf <name>``; ``default``
        # is the global table).  Read past, a route that leaks to
        # another VRF was a route through a next hop of its own, on
        # every target.  The tree has no form for it: where the VRF is
        # not the route's own, the route is left out (below).  And
        # ``disable``: VyOS installs nothing through that next hop.
        # Each is read in the block of the next hop itself (an address,
        # an interface or the discard), with its ``distance``, the
        # ``interface`` a next hop names, and ``segments``: a next hop
        # through SRv6, which the tree has no form for, so the route is
        # left out (below).
        if cur_route is not None and len(stack) == route_depth:
            if key == "distance" and value.isdigit():
                cur_route["metric"] = int(value)
                continue
            if key == "interface" and value and stack[-1][0] == "next-hop":
                cur_route["interface"] = value
                continue
            if key == "segments" and value:
                cur_route["srv6"] = True
                continue
            if key == "vrf" and value:
                looked_up_in = "" if value == "default" else value
                if looked_up_in != cur_route["vrf"]:
                    cur_route["elsewhere"] = True
                continue
            if key == "disable" and not value:
                cur_route["disabled"] = True
                continue

        # A leaf of a route itself: ``blackhole`` or ``reject`` with
        # nothing under it, and ``dhcp-interface <name>``.
        if key in ("blackhole", "reject", "dhcp-interface"):
            where = _route_frame(stack)
            if where is not None:
                if key == "blackhole" and not value:
                    _open_route([*stack, ("blackhole", "")], static_routes)
                elif key == "reject" and not value:
                    routes_not_held["reject"][where] = None
                elif key == "dhcp-interface" and value:
                    routes_not_held["dhcp-interface"][where] = None
                continue

        # Which headers a bond hashes on (interfaces / bonding bondN /
        # hash-policy <p>): no field of the tree holds it, so a row.
        if (
            key == "hash-policy" and value
            and len(stack) == 2
            and stack[0][0] == "interfaces"
            and stack[1][0] == "bonding"
        ):
            bonds_hashed[stack[1][1]] = None
            continue

        # An interface that makes its IPv6 address from a router's
        # advertisements.  A tunnel's ``ipv6`` node is in its row.
        above = _above_autoconf(stack, key, value)
        if above and above[1][0] != "tunnel":
            sc = _current_iface(above)
            if sc is not None:
                sc["autoconf"] = True
                continue
        # And one that makes it from a prefix and its hardware address.
        above, prefix = _above_eui64(stack, key, value)
        if above and above[1][0] != "tunnel":
            sc = _current_iface(above)
            if sc is not None:
                made.made(sc["name"], prefix, "eui64")
                continue

        # ── Phase 2: bond mode (interfaces / bonding bondN / mode <m>) ──
        # `802.3ad` is LACP -> "active"; a bond whose peer needs no
        # aggregate (active-backup, transmit-load-balance,
        # adaptive-load-balance) -> "active-backup"; the rest
        # (round-robin, xor-hash, broadcast) -> "static", a static
        # aggregate; each with how it spreads its traffic
        # (netcanon.migration._bonds).
        if (
            key == "mode" and value
            and len(stack) == 2
            and stack[0][0] == "interfaces"
            and stack[1][0] == "bonding"
        ):
            lg = _touch_lag(stack[1][1])
            lg["mode"], lg["balancing"] = _VYOS_BOND_MODE_TO_CANONICAL.get(
                value, ("static", "hash"),
            )
            continue

        # ── Phase 2: bond member as VyOS prints it: ``member interface``
        # is a leaf of many values, one line each
        # (interfaces / bonding bondN / member / interface ethN) ──
        if (
            key == "interface" and value
            and len(stack) == 3
            and stack[0][0] == "interfaces"
            and stack[1][0] == "bonding"
            and stack[2][0] == "member"
        ):
            _add_lag_member(stack[1][1], value)
            continue

        # ── Phase 2: bond member, legacy 1.2 form
        # (interfaces / ethernet ethN / bond-group bondN) ──
        if (
            key == "bond-group" and value
            and len(stack) == 2
            and stack[0][0] == "interfaces"
            and stack[1][0] == "ethernet"
        ):
            _add_lag_member(value, stack[1][1])
            continue

        # ── Phase 2: local-user password
        # (system / login / user X / authentication / encrypted-password) ──
        if (
            key in ("encrypted-password", "plaintext-password") and value
            and len(stack) == 4
            and stack[0][0] == "system" and stack[1][0] == "login"
            and stack[2][0] == "user" and stack[3][0] == "authentication"
        ):
            _touch_user(stack[2][1])["hash"] = value
            continue

        login_servers.node(stack, key)
        # ``system login user X disable`` locks the account: "Disable
        # (lock) account.  User will not be able to log in" (VyOS,
        # Login/User Management:
        # https://docs.vyos.io/en/latest/configuration/system/login.html).
        if (
            key == "disable" and not value
            and len(stack) == 3
            and stack[0][0] == "system" and stack[1][0] == "login"
            and stack[2][0] == "user"
        ):
            _touch_user(stack[2][1])["disabled"] = True
            continue

        # ``level admin | operator`` (up to 1.2): what the user may do.
        if (
            key == "level"
            and len(stack) == 3
            and stack[0][0] == "system" and stack[1][0] == "login"
            and stack[2][0] == "user"
        ):
            _touch_user(stack[2][1])["level"] = value
            continue

        # ── Phase 2: NTP servers (system/service / ntp / server <host>) ──
        if (
            key == "server" and value
            and len(stack) == 2
            and stack[0][0] in ("system", "service")
            and stack[1][0] == "ntp"
        ):
            ntp_named.append((stack[0][0], value))
            continue

        # The VRF of the whole NTP service (system/service / ntp / vrf
        # <name>): "Bind the NTP service to the specified VRF instance"
        # (VyOS, NTP: https://docs.vyos.io/en/latest/configuration/service/ntp.html).
        if (
            key == "vrf" and value
            and len(stack) == 2
            and stack[0][0] in ("system", "service")
            and stack[1][0] == "ntp"
        ):
            ntp_vrf[stack[0][0]] = value
            continue

        # ── Phase 3: a statement of an SNMP community
        # (service / snmp / community <name> / <leaf>) ──
        if (
            len(stack) == 3
            and stack[0][0] == "service" and stack[1][0] == "snmp"
            and stack[2][0] == "community" and stack[2][1]
        ):
            if key == "authorization":
                communities.state(stack[2][1], *_community_access(value))
            elif key in ("network", "client"):
                _community_entry(stack[2][1], key, value)
            else:
                communities.state(stack[2][1], why=RESTRICTED)
            continue

        # ── Phase 3: SNMP location / contact (service / snmp / <leaf>) ──
        if (
            key in ("location", "contact") and value
            and len(stack) == 2
            and stack[0][0] == "service" and stack[1][0] == "snmp"
        ):
            snmp_seen = True
            if key == "location":
                snmp_location = value
            else:
                snmp_contact = value
            continue

        # The VRF the SNMP agent runs in (service / snmp / vrf <name>,
        # "VRF instance name": vyos-1x ``service_snmp.xml.in``), which
        # every community, user and trap target of the agent is in.
        if (
            key == "vrf" and value
            and len(stack) == 2
            and stack[0][0] == "service" and stack[1][0] == "snmp"
        ):
            snmp_vrf = value
            continue

        # The addresses the SNMP agent listens on (service / snmp /
        # listen-address): with none it "listens on all local IPv4 and
        # IPv6 addresses" (VyOS, SNMP, as its text is indexed).
        if (
            key == "listen-address" and value
            and len(stack) == 2
            and stack[0][0] == "service" and stack[1][0] == "snmp"
        ):
            snmp_listens = True
            continue

        # A ``trap-target <address>`` with nothing under it (VyOS's own
        # guide shows ``set service snmp trap-target 203.0.113.10``).
        if (
            key == "trap-target" and value
            and len(stack) == 2
            and stack[0][0] == "service" and stack[1][0] == "snmp"
        ):
            snmp_seen = True
            trap_hosts.setdefault(value, "")
            continue

        # ``trap-target <address> { community <c> }``: the community
        # the host's traps are sent with.
        if (
            key == "community" and value
            and len(stack) == 3
            and stack[0][0] == "service" and stack[1][0] == "snmp"
            and stack[2][0] == "trap-target" and stack[2][1]
        ):
            trap_hosts[stack[2][1]] = value
            continue

        # ``trap-target <address> { port <n> }``: the port the host's
        # traps are sent to (vyos-1x ``service_snmp.xml.in``, default
        # 162).  The tree holds no host's port, and every output writes
        # a host to port 162, so a host sent to another is left out after
        # the last line, and a row counts it.
        if (
            key == "port" and value
            and len(stack) == 3
            and stack[0][0] == "service" and stack[1][0] == "snmp"
            and stack[2][0] == "trap-target" and stack[2][1]
        ):
            trap_ports[stack[2][1]] = value
            continue

        # ── Phase 3: SNMP v3 config-wide engineID
        # (service / snmp / v3 / engineid <hex>) ──
        if (
            key == "engineid" and value
            and len(stack) == 3
            and stack[0][0] == "service" and stack[1][0] == "snmp"
            and stack[2][0] == "v3"
        ):
            snmp_seen = True
            snmp_engine_id = value
            continue

        # ── Phase 3: SNMP v3 user group
        # (service / snmp / v3 / user <name> / group <g>) ──
        if (
            key == "group" and value
            and len(stack) == 4
            and stack[0][0] == "service" and stack[1][0] == "snmp"
            and stack[2][0] == "v3" and stack[3][0] == "user"
        ):
            _touch_v3_user(stack[3][1])["group"] = value
            continue

        # ── Phase 3: SNMP v3 user auth / privacy leaves
        # (.../ user <name> / {auth|privacy} / {type | plaintext-password
        # | encrypted-password}).  Per the VyOS reference BOTH sub-blocks take
        # the same two spellings.  ``plaintext-password`` used to be missing
        # from this set, so a config using it built a v3 user record with an
        # EMPTY key -- the credential vanished with no warning at all, and an
        # empty value then reads as portable.  (``encrypted-key`` is not a
        # VyOS leaf; it stays accepted only so an older tree cannot regress.)
        if (
            len(stack) == 5
            and stack[0][0] == "service" and stack[1][0] == "snmp"
            and stack[2][0] == "v3" and stack[3][0] == "user"
            and stack[4][0] in ("auth", "privacy")
            and key in ("type", "encrypted-password", "plaintext-password",
                        "encrypted-key")
            and value
        ):
            from ..._usm_keys import LOCALISED, PLAINTEXT  # lazy: policy module
            u = _touch_v3_user(stack[3][1])
            if key == "type":
                if stack[4][0] == "auth":
                    u["auth_proto"] = value.lower()
                else:
                    u["priv_proto"] = value.lower()
            else:
                # WHICH spelling carried the value IS the kind: VyOS hashes a
                # plaintext password itself on commit, whereas an encrypted one
                # it already localised against its OWN agent engine ID.
                kind = PLAINTEXT if key == "plaintext-password" else LOCALISED
                if stack[4][0] == "auth":
                    u["auth_pass"] = value
                    u["auth_kind"] = kind
                else:
                    u["priv_pass"] = value
                    u["priv_kind"] = kind
            continue

        # A single VXLAN device's map (``vlan-to-vni <vlan> vni <vni>``,
        # VyOS 1.4 and later) states a VLAN for each VNI: read when the
        # config has been read, with the device's source and port.
        if (
            len(stack) == 3
            and stack[0][0] == "interfaces" and stack[1][0] == "vxlan"
            and stack[2][0] == "vlan-to-vni"
        ):
            if key == "vni" and value:
                _touch_vxlan(stack[1][1])
                vlan_to_vni.setdefault(stack[1][1], {})[stack[2][1]] = value
            continue

        # ── Phase 5: VXLAN netdev leaves
        # (interfaces / vxlan vxlanN / {vni|group|remote|source-*|port}) ──
        # Every other leaf is a setting the tree has no field for (the
        # device's own address, its MTU, its description): its word is
        # kept for the device's row.  Up to 0.8.2 such a leaf was left
        # out with nothing said, and a ``disable`` was not read: a VNI
        # the source holds down was written live.
        if (
            len(stack) == 2
            and stack[0][0] == "interfaces" and stack[1][0] == "vxlan"
        ):
            vx = _touch_vxlan(stack[1][1])
            if key == "vni" and value.isdigit():
                vx["vni"] = int(value)
            elif key == "disable" and not value:
                vx["disabled"] = True
            elif not value:
                vx["unread"][_shown_word(key)] = None
            elif key == "group":
                vx["mcast"] = value
            elif key == "remote":
                once.add(vx["flood"], value)
            elif key == "source-address":
                # An address, never an interface's name: the interface
                # whose first address it is is found when the config
                # has been read (``vtep_source_by_its_address``).
                vx["address"] = value
            elif key in ("source-interface", "link", "dev"):
                vx["source"] = value
            elif key == "port" and value.isdigit():
                vx["udp_port"] = int(value)
            else:
                vx["unread"][_shown_word(key)] = None
            continue

        # A tunnel's own leaves: its encapsulation, its two ends, and
        # any other that is not an interface's, said in a row.
        if (
            len(stack) == 2
            and stack[0][0] == "interfaces" and stack[1][0] == "tunnel"
            and stack[1][1]
            and tunnels.leaf(stack[1][1], key, value)
        ):
            continue

        # interface leaves
        sc = _current_iface(stack)
        if sc is not None:
            _apply_iface_leaf(sc, key, value)
            continue

        # Anything else (service / deeper protocols / nat / firewall /
        # system login / ...) is parse-and-ignore in v1.

    # A tunnel of an encapsulation the tree does not hold is left out.
    tunnels_left_out = tunnels.resolve(iface_scratch)
    intent.interfaces = [
        _build_iface(iface_scratch[name]) for name in iface_order
        if name not in tunnels_left_out
    ]
    stay_routed(intent.interfaces, made.ports())
    intent.static_routes = [
        CanonicalStaticRoute(
            destination=r["destination"],
            gateway=r["gateway"],
            interface=r["interface"],
            metric=r["metric"],
            vrf=r["vrf"],
        )
        for r in static_routes
        if not r["disabled"] and not r["elsewhere"] and not r["srv6"]
    ]
    _count_routes_with_no_next_hop(stated_routes, static_routes, routes_not_held)
    # A next hop held disabled is a statement the source does not
    # run, so its row is a left-out row; a route whose next hop is
    # in another VRF is in force there, so its row is a section.
    routes_left_out = [
        ("disabled-route", r["path"]) for r in static_routes if r["disabled"]
    ]
    routes_elsewhere = sum(
        1 for r in static_routes if r["elsewhere"] and not r["disabled"]
    )
    routes_srv6 = sum(
        1 for r in static_routes
        if r["srv6"] and not r["disabled"] and not r["elsewhere"]
    )

    # ── Phase 2 surfaces ──
    intent.local_users = [
        CanonicalLocalUser(
            name=name,
            privilege_level=15 if (
                users[name]["level"] == _FULL_LEVEL
                and not users[name]["operator"]
            ) else 1,
            # VyOS states no role (netcanon/migration/_roles.py).
            hashed_password=users[name]["hash"],
            # ``disable``: no target but VyOS is handed such an account
            # (netcanon/migration/_disabled_accounts.py).
            disabled=users[name]["disabled"],
        )
        for name in user_order
    ]
    # A server of an NTP service bound to a VRF is reached in it, and
    # the tree has no VRF for a server: it is left out and counted.
    # ``default`` is the global table, as it is for a next hop.
    ntp_elsewhere: dict[str, set[tuple[str, str]]] = {"system": set(), "service": set()}
    for root, host in ticked(ntp_named):
        vrf = ntp_vrf.get(root, "default")
        if vrf == "default":
            once.add(ntp_servers, host)
        else:
            ntp_elsewhere[root].add((vrf, host))
    intent.ntp_servers = list(ntp_servers)
    intent.lags = [
        CanonicalLAG(
            name=name,
            members=list(lags[name]["members"]),
            mode=lags[name]["mode"],
            balancing=lags[name]["balancing"],
        )
        for name in lag_order
    ]

    # ── Phase 3 surfaces ──
    for community in ticked({**community_networks, **community_hosts}):
        why, clients = _community_clients(
            community_networks.get(community, set()),
            community_hosts.get(community, set()),
        )
        communities.state(community, why=why, clients=clients)
    # The v3 trap targets: a host each where it states only what it and
    # its user hold; the others are the row of :mod:`.snmp_targets`.
    v3_hosts, v3_target_unread = v3_targets.resolve(v3_users)
    # The v1/v2c trap targets sent to a port other than 162: no host of
    # the tree (``trap_ports``), and a row.
    sent_elsewhere = {
        address for address, port in ticked(trap_ports.items())
        if port != TRAP_PORT and address in trap_hosts
    }
    snmp_hosts = [
        *(
            CanonicalSNMPTrapHost(address=address, community=community)
            for address, community in ticked(trap_hosts.items())
            if address not in sent_elsewhere
        ),
        *v3_hosts,
    ]
    snmp_users = [
        CanonicalSNMPv3User(
            name=name,
            group=v3_users[name]["group"],
            auth_protocol=v3_users[name]["auth_proto"],
            auth_passphrase=v3_users[name]["auth_pass"],
            auth_kind=v3_users[name]["auth_kind"],
            priv_protocol=v3_users[name]["priv_proto"],
            priv_passphrase=v3_users[name]["priv_pass"],
            priv_kind=v3_users[name]["priv_kind"],
            engine_id=snmp_engine_id,
        )
        for name in v3_user_order
    ]
    # An agent bound to a VRF other than ``default`` (the global table)
    # answers and sends only in it: no community, user or trap target of
    # it is read (:func:`_agent_elsewhere`, :func:`_agent_in_a_vrf_rows`).
    agent_rows: list[str] = []
    if _agent_elsewhere(snmp_vrf):
        communities.set_aside(_ANSWERED_IN_A_VRF)
        agent_rows = _agent_in_a_vrf_rows(len(snmp_hosts), len(snmp_users))
        snmp_hosts, snmp_users = [], []
    if snmp_seen:
        intent.snmp = CanonicalSNMP(
            communities=communities.read(),
            location=snmp_location,
            contact=snmp_contact,
            trap_hosts=snmp_hosts,
            v3_users=snmp_users,
        )
    # An SNMPv3 user whose group restricts it, and every trap target
    # sent as it (:func:`_v3_group_or_view`).
    v3_rows = (
        v3_groups.keep(intent.snmp, "service snmp v3 user")
        if intent.snmp is not None else []
    )
    if snmp_listens:
        agent_rows += answered_in_part(
            intent.snmp, "service snmp listen-address", "at the addresses it names",
        )
    intent.routing_instances = [
        CanonicalRoutingInstance(name=name) for name in vrf_order
    ]

    # ── Phase 5: VXLAN netdevs.  A single VXLAN device's map states a
    # VLAN for each VNI.  A netdev with a ``vni`` of its own carries no
    # VLAN (the L2 binding lives on a separate bridge), but the canonical
    # field is required: ``vlan_id`` is derived, deterministically so it
    # survives the round-trip, and the record says so (``vlan_derived``).
    # It is a VLAN no other VNI of the config is on
    # (:func:`_derived_vlan_ids`).
    # Sorted by vni (the round-trip does not normalise ``vxlan_vnis``
    # order). ──
    vxlan_vnis = []
    map_not_read: dict[str, int] = {}
    # A device that states ``disable`` carries none of its VNIs: it is
    # left out, its map with it, and a left-out row says so.
    vxlans_left_out = [
        ("disabled-vxlan", ("interfaces", "vxlan", name))
        for name in vxlan_order if vxlans[name]["disabled"]
    ]
    vxlans_with_no_vni = [
        name for name in vxlan_order
        if not vxlans[name]["disabled"] and vxlans[name]["vni"] is None
        and not vlan_to_vni.get(name)
    ]
    own_vni: list[tuple[str, dict]] = []
    for name in vxlan_order:
        vx = vxlans[name]
        if vx["disabled"]:
            continue
        for vlan_text, vni_text in vlan_to_vni.get(name, {}).items():
            vlan = _number_in(vlan_text, 1, 4094)
            mapped = _number_in(vni_text, 1, 16777215)
            if vlan is None or mapped is None:
                map_not_read[name] = map_not_read.get(name, 0) + 1
                continue
            vxlan_vnis.append(
                CanonicalVxlan(
                    vlan_id=vlan,
                    vni=mapped,
                    mcast_group=vx["mcast"],
                    flood_list=list(vx["flood"]),
                    source_interface=vx["source"],
                    source_address=vx["address"],
                    udp_port=(
                        vx["udp_port"] if vx["udp_port"] is not None else 8472
                    ),
                )
            )
        if vx["vni"] is not None:
            own_vni.append((name, vx))
    given, _none_left = _derived_vlan_ids(
        [vx["vni"] for _name, vx in own_vni], {v.vlan_id for v in vxlan_vnis},
    )
    vxlans_given_no_vlan = [
        name for name, vx in own_vni if vx["vni"] not in given
    ]
    for _name, vx in own_vni:
        vni = vx["vni"]
        if vni not in given:
            continue
        vxlan_vnis.append(
            CanonicalVxlan(
                vlan_id=given[vni],
                vlan_derived=True,
                vni=vni,
                mcast_group=vx["mcast"],
                flood_list=list(vx["flood"]),
                source_interface=vx["source"],
                source_address=vx["address"],
                udp_port=vx["udp_port"] if vx["udp_port"] is not None else 8472,
            )
        )
    intent.vxlan_vnis = sorted(vxlan_vnis, key=lambda v: v.vni)
    # A ``source-interface`` is the device the VXLAN rides on (the
    # kernel's ``dev``), not the address its packets leave from, so no
    # address is taken from it: only an address is read for a name.
    vtep_source_by_its_address(intent)
    if in_set_lines is not None:
        in_no_node, first_in_no_node = in_set_lines
    # The rows of the Tier-3 sections first, from the tree the walker
    # read (a set form converted), then the parser's own, each kept once.
    intent.dropped_tier3_sections = list(dict.fromkeys([
        *vyos_section_rows(sections),
        *filter_rows([*uses.rows(), *chains.rows()]),
        *bridges.rows(),
        *made.rows(),
        *others.rows(),
        *vif_s_rows,
        *login_servers.rows(),
        *left_out_rows(routes_left_out, rest="disabled-route"),
        *next_hop_elsewhere_rows(
            "protocols static", routes_elsewhere,
            "next-hop <address> vrf <name>, or interface <name> vrf <name>",
        ),
        *_routes_not_held_rows(routes_not_held, routes_srv6),
        *(
            [hash_not_read_row("interfaces bonding hash-policy", bonds_hashed)]
            if bonds_hashed else []
        ),
        *_autoconf_beside_dhcpv6_rows([
            name for name in iface_order
            if name not in tunnels_left_out
            and iface_scratch[name]["autoconf"]
            and iface_scratch[name]["dhcp_client_v6"]
        ]),
        *(
            row for root in ("system", "service")
            for row in server_elsewhere_rows(
                f"{root} ntp", len(ntp_elsewhere[root]), "vrf <name>",
            )
        ),
        *([unread_zone_row(
            "system time-zone", "not a name of the tz database",
        )] if zone_unread else []),
        *_vlan_to_vni_rows(map_not_read),
        *left_out_rows(vxlans_left_out, rest="disabled-vxlan"),
        *_vxlan_device_rows(vxlans, vxlan_order, vxlans_with_no_vni),
        *_no_vlan_left_rows(vxlans_given_no_vlan),
        *communities.rows("service snmp community"),
        *([
            f"service snmp trap-target: {len(sent_elsewhere)} trap target(s) "
            "sent to a port other than 162 (port <n>): the tree holds no "
            "host's port, and every output writes a host to port 162; not "
            "translated"
        ] if sent_elsewhere else []),
        *agent_rows,
        *v3_rows,
        *([_V3_TARGET_ROW] if v3_target_unread else []),
        *tunnels.rows(),
        *unread_node_rows(
            unread_paths, in_no_node=in_no_node, first_in_no_node=first_in_no_node,
        ),
    ]))

    logger.debug(
        "vyos parsed: hostname=%r ifaces=%d routes=%d users=%d lags=%d "
        "ntp=%d snmp=%s vrfs=%d vxlans=%d (input=%d chars)",
        intent.hostname, len(intent.interfaces), len(intent.static_routes),
        len(intent.local_users), len(intent.lags), len(intent.ntp_servers),
        intent.snmp is not None, len(intent.routing_instances),
        len(intent.vxlan_vnis),
        len(raw),
    )
    return intent


#: The frames of a static route, VyOS 1.4's and 1.3's.
_ROUTE_FRAMES = frozenset({
    "route", "route6", "interface-route", "interface-route6",
})

#: The frames that open a next hop of a static route, each with the
#: route frames it belongs under (vyos-1x, ``static-route.xml.i``;
#: VyOS, "Static", 1.3 and 1.4): an address (``next-hop``), an
#: interface (``interface``; 1.3's ``next-hop-interface``), or the
#: discard (``blackhole``: "Configure a blackhole route for the
#: specified subnet").
_HOP_FRAMES: dict[str, tuple[str, ...]] = {
    "next-hop": ("route", "route6"),
    "interface": ("route", "route6"),
    "blackhole": ("route", "route6"),
    "next-hop-interface": ("interface-route", "interface-route6"),
}

#: ``blackhole`` is read as the tree's route that discards
#: (:data:`~netcanon.migration.canonical.intent.DISCARD_HOP`), which
#: answers nothing; a ``reject`` route, which answers with an ICMP
#: error, is not read as one.

#: The routes the tree has no form for, by kind, with what the row of
#: each says: "Configure a reject route for the specified subnet",
#: "a static route that derives its next-hop IP address from the
#: specified DHCP-enabled interface" (VyOS, "Static", rolling), and
#: a route of ``protocols static table <N>``, the table a policy
#: route sends traffic to (VyOS, "Policy examples").
_ROUTES_NOT_HELD: dict[str, str] = {
    "reject": (
        "reject route(s): a reject route discards with an ICMP error "
        "to the sender, which the tree's one discard (a route to "
        f"{DISCARD_HOP}) does not say"
    ),
    "dhcp-interface": (
        "route(s) through the gateway DHCP gives an interface "
        "(dhcp-interface <name>): the tree has no form for a gateway "
        "learned by DHCP"
    ),
    "table": (
        "route(s) of a routing table other than the main one (table "
        "<id>, which policy routing sends traffic to): the tree has no "
        "form for such a table"
    ),
    "no-next-hop": (
        "route(s) that state no next hop: the tree has no form for a "
        "route with none"
    ),
}


def _route_frame(stack: list[tuple[str, str]]) -> tuple[str, str] | None:
    """The VRF and destination of the static route whose frame is the
    last of *stack*, or None where it is no such frame.

    A route is read at the top of the config (the global table) and
    under ``vrf / name <X>`` (a route of VRF X).  Matched on the
    last frames alone, a route of a VRF was a route of the
    global table on every target, VyOS included, in a job that said
    ``completed``.
    """
    if len(stack) == 3:
        vrf = ""
    elif (
        len(stack) == 5
        and stack[0][0] == "vrf"
        and stack[1][0] == "name"
        and stack[1][1]
    ):
        vrf = stack[1][1]
    else:
        return None
    if (
        stack[-3][0] == "protocols"
        and stack[-2][0] == "static"
        and stack[-1][0] in _ROUTE_FRAMES
        and stack[-1][1]
    ):
        return vrf, _unquote(stack[-1][1])
    return None


def _table_route(stack: list[tuple[str, str]]) -> tuple[str, str] | None:
    """The table and destination of the route whose frame is the last
    of *stack*, where that is ``protocols / static / table <N> /
    route <CIDR>``; otherwise None."""
    if (
        len(stack) == 4
        and stack[0][0] == "protocols"
        and stack[1][0] == "static"
        and stack[2][0] == "table"
        and stack[3][0] in _ROUTE_FRAMES
        and stack[3][1]
    ):
        return stack[2][1], _unquote(stack[3][1])
    return None


def _number_in(text: str, low: int, high: int) -> int | None:
    """*text* as a number from *low* to *high*, or None: digits of ASCII
    only, and no more of them than *high* has."""
    if not (text.isascii() and text.isdigit()) or len(text) > len(str(high)):
        return None
    number = int(text)
    return number if low <= number <= high else None


def _vlan_to_vni_rows(entries: dict[str, int]) -> list[str]:
    """The row of the ``vlan-to-vni`` entries of single VXLAN devices
    that are not read (a VLAN that is not 1-4094, or a VNI that is not
    1-16777215), or none: one row, naming a few devices and the count of
    the rest."""
    if not entries:
        return []
    names = list(entries)
    shown = ", ".join(names[:3])
    more = f" and {len(names) - 3} more" if len(names) > 3 else ""
    count = sum(entries.values())
    return [
        f"interfaces vxlan vlan-to-vni: {count} VLAN-to-VNI mapping(s) of a "
        f"single VXLAN device ({shown}{more}) whose VLAN is not 1-4094 or "
        "whose VNI is not 1-16777215: not translated"
    ]


def _shown_word(text: str) -> str:
    """A setting's word as a row shows it: the word where it is one
    (:data:`_NODE_WORD_RE`), and ``(a setting)`` otherwise, so that
    no value reaches a row."""
    return text if _NODE_WORD_RE.match(text) else "(a setting)"


def _vxlan_device_rows(
    vxlans: dict[str, dict], order: list[str], with_no_vni: list[str],
) -> list[str]:
    """The rows of the VXLAN devices that are in force and not
    translated whole: those that state settings the tree has no field
    for (the device's own address, its MTU, its description, a node
    such as ``parameters``), and those that state no VNI and no map.
    A disabled device has a left-out row of its own instead.  A row
    names a few devices and counts the rest, and shows a setting's
    word, never its value.

    Args:
        vxlans: What was read of each device, by name.
        order: The devices' names, in the order they were met.
        with_no_vni: The devices that state neither a ``vni`` nor a
            ``vlan-to-vni`` map, and are not disabled.

    Returns:
        Up to two rows.
    """
    rows: list[str] = []
    # A set, asked once a device: the list itself, asked for every
    # device, cost the square of the devices (24,000 that state no VNI,
    # a megabyte of text, took four seconds to read).
    no_vni = set(with_no_vni)
    names = [
        name for name in order
        if vxlans[name]["unread"] and not vxlans[name]["disabled"]
        and name not in no_vni
    ]
    if names:
        words = list(dict.fromkeys(
            word for name in names for word in vxlans[name]["unread"]
        ))
        rows.append(
            f"interfaces vxlan: {len(names)} VXLAN device(s) "
            f"({a_few_named(names)}) state settings that are not "
            f"translated ({a_few_named(words)}): the VNI is written with "
            "its source, its remote ends or group, and its port"
        )
    if with_no_vni:
        rows.append(
            f"interfaces vxlan: {len(with_no_vni)} VXLAN device(s) "
            f"({a_few_named(with_no_vni)}) state no VNI and no "
            "vlan-to-vni map, so the tree holds no VNI of them: not "
            "translated"
        )
    return rows


def _derived_vlan_ids(
    vnis: list[int], stated: set[int],
) -> tuple[dict[int, int], list[int]]:
    """The VLAN each VNI of a ``vxlan`` device of its own is given, and
    the VNIs no VLAN is left for.

    VyOS binds such a VNI to a bridge and states no VLAN for it, and
    the tree's field is required: the VNI is given
    ``((vni - 1) % 4094) + 1`` (VNI 10010 is VLAN 1822).  Up to 0.8.2
    two VNIs that came to the same id -- VNI 10 and VNI 4104, or a VNI
    whose id is a VLAN the ``vlan-to-vni`` map of a device states --
    were both written on that VLAN onto every target that binds a VNI
    to a VLAN, each of which holds one VNI a VLAN: on the device one
    binding took the other's place.  So the id is the first, counting
    up from that one and round from 4094 to 1, that no stated VLAN and
    no smaller VNI has; a VNI is given one VLAN however many devices
    state it.  Where every id is taken, the VNI is given none.

    Args:
        vnis: The VNIs, as the devices state them (one may repeat).
        stated: The VLANs the maps of single VXLAN devices state.

    Returns:
        ``(given, none_left)``: the VLAN of each VNI given one, and the
        VNIs given none, smallest first.
    """
    taken = set(stated)
    given: dict[int, int] = {}
    none_left: list[int] = []
    # The ids nobody has, in order: made at the first VNI whose own id
    # is taken, and kept as each is given.
    free: list[int] | None = None
    for vni in sorted(set(vnis)):
        first = ((vni - 1) % 4094) + 1
        if first in taken and free is None:
            charge("vlan_ids", len(EVERY_VLAN_ID), "vxlan vni", "VLAN ids a VNI can be given")
            free = [vlan for vlan in EVERY_VLAN_ID if vlan not in taken]
        if first not in taken:
            vlan = first
            if free is not None:
                free.pop(bisect_left(free, first))
        elif free:
            vlan = free.pop(bisect_left(free, first) % len(free))
        else:
            none_left.append(vni)
            continue
        given[vni] = vlan
        taken.add(vlan)
    return given, none_left


def _no_vlan_left_rows(names: list[str]) -> list[str]:
    """The row of the VXLAN devices whose VNI no VLAN id is left for
    (:func:`_derived_vlan_ids`), or none."""
    if not names:
        return []
    return [
        f"interfaces vxlan: {len(names)} VXLAN device(s) "
        f"({a_few_named(names)}) state a VNI that no VLAN id is left for, "
        "every id being another VNI's: not translated"
    ]


def _note_a_route(
    stack: list[tuple[str, str]], stated: dict[tuple[str, str], None],
) -> None:
    """Keep on *stated* the static route whose block has just opened, if
    the last frame of *stack* is one (:func:`_route_frame`)."""
    where = _route_frame(stack)
    if where is not None:
        stated[where] = None


def _count_routes_with_no_next_hop(
    stated: dict[tuple[str, str], None], routes: list[dict],
    not_held: dict[str, dict[tuple[str, str], None]],
) -> None:
    """Count on *not_held* the routes of *stated* with none of the next
    hops :func:`_open_route` made a scratch of, a disabled one
    included (it has a row of its own), and in no other kind."""
    with_one = {(route["vrf"], route["destination"]) for route in routes}
    for kind in ("reject", "dhcp-interface"):
        with_one.update(not_held[kind])
    not_held["no-next-hop"].update(
        (where, None) for where in stated if where not in with_one
    )


def _routes_not_held_rows(
    not_held: dict[str, dict[tuple[str, str], None]], srv6: int,
) -> list[str]:
    """One row for each kind of static route the tree has no form for,
    with how many.  A row names no destination, VRF or table: each
    route is in force on the router, so the row is a section, not a
    statement left out, and it holds the job."""
    rows = [
        row_that_holds_the_job(f"protocols static: {len(not_held[kind])} {says}; not translated")
        for kind, says in _ROUTES_NOT_HELD.items()
        if not_held[kind]
    ]
    if srv6:
        rows.append(row_that_holds_the_job(
            f"protocols static: {srv6} route(s) through SRv6 segments "
            "(next-hop <address> segments <list>): the tree has no form "
            "for a segment list; not translated"
        ))
    return rows


def _open_route(
    stack: list[tuple[str, str]], routes: list[dict],
) -> dict | None:
    """Create a static-route scratch when a block that opens one of its
    next hops opens.

    Expects the last frame of *stack* to be one of
    :data:`_HOP_FRAMES` and the frame before it a route frame it
    belongs under (:func:`_route_frame`): ``next-hop <address>`` is
    the route's gateway, ``interface <name>`` and
    ``next-hop-interface <name>`` its interface, ``blackhole`` the
    discard (:data:`~netcanon.migration.canonical.intent.DISCARD_HOP`).
    Up to 0.7.7 only ``next-hop`` was
    read, and a route out an interface or to the discard was dropped
    with nothing said.  Returns the new scratch dict (so the caller
    can attach a ``distance`` metric, the interface a next hop names,
    the VRF it is looked up in, ``disable`` or ``segments``) or None
    when the path doesn't match.
    """
    kind, arg = stack[-1]
    where = _route_frame(stack[:-1])
    if where is None or stack[-2][0] not in _HOP_FRAMES.get(kind, ()):
        return None
    gateway, interface = "", ""
    if kind == "blackhole":
        interface = DISCARD_HOP
    elif not arg:
        return None
    elif kind == "next-hop":
        gateway = _unquote(arg)
    else:
        interface = _unquote(arg)
    vrf, dest = where
    route = {
        "destination": dest, "gateway": gateway, "interface": interface,
        "metric": 0, "vrf": vrf, "elsewhere": False, "disabled": False,
        "srv6": False,
        "path": [word for frame in stack for word in frame if word],
    }
    routes.append(route)
    return route


def _above_autoconf(
    stack: list[tuple[str, str]], key: str, value: str,
) -> list[tuple[str, str]]:
    """The nodes above the ``ipv6 address autoconf`` this leaf is, or an
    empty list for any other leaf.

    A config prints it as ``ipv6 { address { autoconf } }``.  ``address``
    is a leaf of an interface, so the set form's ``ipv6 address autoconf``
    is read as the leaf ``address autoconf`` inside ``ipv6``.
    """
    if key == "autoconf" and stack[-2:] == [("ipv6", ""), ("address", "")]:
        above = stack[:-2]
    elif key == "address" and value == "autoconf" and stack[-1:] == [("ipv6", "")]:
        above = stack[:-1]
    else:
        return []
    return above if len(above) > 1 else []


def _above_eui64(
    stack: list[tuple[str, str]], key: str, value: str,
) -> tuple[list[tuple[str, str]], str]:
    """The nodes above the ``ipv6 address eui64 <prefix>`` this leaf is
    and its prefix, or an empty list for any other leaf.  The two forms
    are those of :func:`_above_autoconf`."""
    word, _, prefix = value.partition(" ")
    if key == "eui64" and value and stack[-2:] == [("ipv6", ""), ("address", "")]:
        above, prefix = stack[:-2], value
    elif key == "address" and word == "eui64" and prefix and stack[-1:] == [("ipv6", "")]:
        above = stack[:-1]
    else:
        return [], ""
    return (above if len(above) > 1 else []), prefix.strip(" '\"")


def _autoconf_beside_dhcpv6_rows(names: list[str]) -> list[str]:
    """The row for the interfaces *names*, each both a DHCPv6 client and
    one that makes an address from a router's advertisements: VyOS runs
    the two side by side, and the tree holds one."""
    if not names:
        return []
    return [
        f"interfaces ipv6 address autoconf: {len(names)} interface(s) "
        f"({a_few_named(names)}) make an address from a router's "
        "advertisements beside the one they take by DHCPv6 (address "
        "dhcpv6): the tree holds one of the two, and the DHCPv6 client is "
        "the one translated"
    ]


def _apply_iface_leaf(sc: dict, key: str, value: str) -> None:
    """Apply one interface-block leaf to the scratch dict."""
    if key == "address" and value:
        if value.lower() == "dhcp":
            sc["dhcp_client"] = True
        elif value.lower() == "dhcpv6":
            sc["dhcp_client_v6"] = "dhcp6"
        elif "/" in value:
            addr, _, plen = value.partition("/")
            try:
                prefix = int(plen)
            except ValueError:
                return
            if _is_v6(addr):
                sc["ipv6"].append({"ip": addr, "prefix_length": prefix})
            else:
                sc["ipv4"].append({"ip": addr, "prefix_length": prefix})
    elif key == "description":
        sc["description"] = value
    elif key == "disable":
        sc["enabled"] = False
    elif key == "mtu" and value.isdigit():
        sc["mtu"] = int(value)
    elif key == "vrf" and value:
        # ── Phase 3: per-interface VRF binding.  Stamps the scratch
        # only — never materialises a routing-instance (phantom guard).
        sc["vrf"] = value
    # hw-id / mac / other leaves → parse-and-ignore.


def _build_iface(sc: dict) -> CanonicalInterface:
    """Convert an interface scratch dict into a CanonicalInterface."""
    return CanonicalInterface(
        name=sc["name"],
        description=sc.get("description", ""),
        enabled=sc.get("enabled", True),
        mtu=sc.get("mtu"),
        ipv4_addresses=[
            CanonicalIPv4Address(ip=a["ip"], prefix_length=a["prefix_length"])
            for a in sc.get("ipv4", [])
        ],
        ipv6_addresses=[
            # Scope is a pure function of the address bytes: VyOS has no
            # ``link-local`` keyword (the ``address fe80::.../64`` line is
            # identical to a global one), so re-infer it from the fe80::/10
            # prefix (RFC 4291 §2.4) rather than hardcoding ``global``.
            # Without this a cross-vendor target (cisco/arista/nxos) renders
            # the fe80 address WITHOUT the mandatory ``link-local`` keyword —
            # invalid CLI on the target.  Same inference already shipped for
            # cisco_iosxe_cli + aruba_aoscx.
            CanonicalIPv6Address(
                ip=a["ip"],
                prefix_length=a["prefix_length"],
                scope="link-local" if _is_link_local_v6(a["ip"]) else "global",
            )
            for a in sc.get("ipv6", [])
        ],
        dhcp_client=sc.get("dhcp_client", False),
        dhcp_client_v6=(
            sc.get("dhcp_client_v6") or ("slaac" if sc.get("autoconf") else "")
        ),
        lag_member_of=sc.get("lag_member_of"),
        vrf=sc.get("vrf", ""),
        dot1q_vlan=sc.get("dot1q_vlan"),
        interface_type=sc.get("interface_type", ""),
        tunnel_type=sc.get("tunnel_type", ""),
        tunnel_source_address=sc.get("tunnel_source_address", ""),
        tunnel_destination=sc.get("tunnel_destination", ""),
    )
