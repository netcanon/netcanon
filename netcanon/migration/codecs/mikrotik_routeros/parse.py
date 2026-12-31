"""
MikroTik RouterOS parser — ``/export`` CLI form to ``CanonicalIntent``.

Extracted from ``codec.py`` during the parse/render split per the
``codecs/README.md`` split-codec convention.  Public function
(consumed by ``codec.py::MikroTikRouterOSCodec.parse()``):

* :func:`parse_intent` — one-shot parse entry: raw text in, fully-
  populated :class:`CanonicalIntent` out.

Each command in a RouterOS ``/export`` is a self-contained line; the
parser dispatches on the leading path (``/ip address``,
``/interface ethernet``, ``/ipv6 address``, etc.).  Stable across
RouterOS 6-7.

Wave B adds **VRRP groups** under ``/interface vrrp`` (top-level
section, two-stage parse correlation): each declaration carries
``interface=<parent> vrid=N priority preemption-mode v3-protocol
authentication+password interval``, and the separate
``/ip address add address=X interface=<vrrp-name>`` line that
populates the virtual IP is correlated via a pseudo-name scratch
map.  ``v3-protocol=ipv6`` routes the VIP into ``virtual_ipv6s``
instead of ``virtual_ips``.  Groups attach to the parent
:class:`CanonicalInterface` (named by the ``interface=`` attribute),
not to the virtual ``vrrp<N>`` pseudo-interface.

Shared helpers (``_is_ethernet_name``, ``_is_vlan_name``,
``_infer_iface_type_from_name``, ``_sort_interfaces``) live here and
are imported by :mod:`.render` — one directional edge, no circular
risk, per the README's split-codec guidance.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from collections.abc import Iterable, Iterator, Mapping, Set
from itertools import groupby, islice
from typing import Any, ClassVar, NamedTuple

from ..._bonds import hash_not_read_row
from ..._filters_in_use import rules_in_force
from ..._tier3_detection import filter_rows, left_out_rows, row_that_holds_the_job, unread_menu_rows
from ..._time_zones import unread_zone_row, zone_name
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
    CanonicalStaticRoute,
    CanonicalVlan,
    CanonicalVRRPGroup,
)
from ...limits import charge, tick, ticked
from .._dhcp_pools import as_int, as_text
from .._helpers import (
    CLIENTS_NOT_STATED,
    RESTRICTED,
    VRRP_VERSION_NOT_STATED,
    Communities,
    Uniques,
    a_few_named,
    a_tag,
    server_elsewhere_rows,
)
from .._input_shape import detect_input_shape
from .._lost_addresses import LostAddresses
from .._made_addresses import MadeAddresses, stay_routed
from .._snmp_reach import (
    ANSWERED_IN_ANOTHER_VRF,
    agent_in_another_vrf,
    agent_off,
    says_nothing,
    users_left_out,
)
from ..base import ParseError
from .bridge_ports import bridge_rows
from .dialled_interfaces import MENUS as DIALLED_MENUS
from .dialled_interfaces import note_a_client
from .later_lines import Unsettled, begins_a_command, settle, stated
from .later_ports import may_be_shut_row, says_state_only, shut_by_later_lines
from .port_names import classify_port_name, is_factory_port_name

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Top-level entry
# ---------------------------------------------------------------------------


def parse_intent(raw: str) -> CanonicalIntent:  # noqa: C901
    """Parse RouterOS ``/export verbose`` text into a
    :class:`CanonicalIntent`.

    Raises:
        ParseError: On empty input or input that clearly isn't
            RouterOS (XML, JSON, etc).
    """
    if not raw.strip():
        raise ParseError(
            "mikrotik_routeros: empty input",
            snippet="",
        )
    # Shape sanity — Round-4.2 shared helper tolerates leading
    # shell-echo / banner framing on real captures.
    shape = detect_input_shape(raw)
    if shape == "xml":
        raise ParseError(
            "mikrotik_routeros: input looks like XML, not RouterOS "
            "export.  Use the opnsense or cisco_iosxe codec instead.",
            snippet=raw.lstrip()[:120],
        )
    if shape == "json":
        raise ParseError(
            "mikrotik_routeros: input looks like JSON, not RouterOS "
            "export.",
            snippet=raw.lstrip()[:120],
        )

    intent = CanonicalIntent(
        source_vendor="mikrotik_routeros",
        source_format="cli-mikrotik",
    )
    intent.source_version = _extract_version(raw)

    # Group lines, their `\` continuations joined on, by the menu each
    # is in.
    menus = _group_by_section(raw)
    sections = menus.groups
    # The menus that have lines and that no handler below reads.
    unread: list[str] = []

    # Walk each section with a section-specific handler.
    # Interfaces need to be assembled across multiple sections
    # (ethernet sets properties, vlan adds a new interface, ip
    # address attaches addresses) so we carry an accumulator.
    iface_by_name: dict[str, CanonicalInterface] = {}
    # Each VLAN interface's tag and the VLAN records made for it,
    # until the whole config says what its parent is.
    vlan_ifaces: dict[str, tuple[int, list[CanonicalVlan]]] = {}
    # The VLAN interfaces whose tag is an 802.1ad service tag.
    service_tagged: set[str] = set()
    # The VLAN interfaces whose ``vlan-id=`` is no VLAN id.
    no_id: dict[str, None] = {}
    # Every name ``/interface ethernet`` sets something on: a port,
    # whatever its name.
    ethernet_names: set[str] = set()

    # A DHCP server names its /ip pool, and its options are those of
    # the /ip dhcp-server network entry that holds its addresses,
    # wherever in the file either is: the three sections are read
    # once the whole file has been (:class:`_DHCPServers`).
    dhcp = _DHCPServers(intent.source_version)
    clients = _DHCPClients(intent.source_version)

    # VRRP scratch — keyed by the VRRP pseudo-interface name (the
    # ``name=`` attribute on the ``/interface vrrp add`` line, e.g.
    # ``vrrp10``).  RouterOS models the VRRP group as a pseudo-
    # interface declared in ``/interface vrrp`` and then binds the
    # virtual IP via a separate ``/ip address add ... interface=<X>``
    # line where ``<X>`` references the pseudo-name.  Parsing is
    # therefore two-stage: first collect the scratch records, then
    # post-pass the ``/ip address`` lines to attach virtual IPs by
    # cross-referencing the pseudo-name.  See ``docs/v0.2.0-planning/
    # 01-vrrp-canonical/03-parse-render-touchpoints.md`` §6 for the
    # full design.
    #
    # Pre-walk to populate the scratch dict BEFORE the main section
    # walker runs.  RouterOS ``/export`` typically emits
    # ``/interface vrrp`` before ``/ip address`` so a single in-order
    # pass would work for well-formed input, but the pre-walk keeps
    # the cross-reference robust against hand-edited / reordered
    # exports where ``/ip address`` precedes ``/interface vrrp``.
    vrrp_scratch: dict[str, dict[str, Any]] = {}
    # The keys of a tunnel's ``add`` line the parser does not read, by
    # menu and tunnel: a row each menu (:func:`_tunnel_rows`).
    tunnel_unread: dict[str, dict[str, set[str]]] = {}
    # The bonds that state which headers they hash on
    # (``transmit-hash-policy``), which the tree has no field for: a
    # row.
    bonds_hashed: dict[str, None] = {}
    # The addresses the source holds disabled (``disabled=yes``): left
    # out, a row each (:func:`left_out_rows`).
    addresses_held_disabled: list[tuple[str, list[str]]] = []
    # The IPv6 addresses the router makes itself (``eui-64=yes``) or
    # takes the prefix of from a pool (``from-pool=``).
    made = MadeAddresses()
    # The interfaces that take their address from what they call.
    lost = LostAddresses()
    servers = _Servers()
    routes_left_out = {section: _RoutesLeftOut(section) for section in _ROUTE_SECTIONS}
    # The v1/v2c communities, each with what its lines say
    # (:func:`_parse_snmp_community`); read after the last section.
    communities = Communities(default=False)
    community_lines: list[str] = []
    # The SNMPv3 user records that a list of addresses, or no read
    # access, limits, by name; and what ``/snmp`` says of the service.
    users_limited: set[str] = set()
    service = _SnmpService()
    # How many entries of ``/radius`` the source holds disabled.
    radius_left_out = 0
    # The lines of ``/user``, wherever in the file they are, and those
    # of ``/user group``.
    user_lines: list[str] = []
    group_lines: list[str] = []
    # The trap hosts and what they are sent: read after the last section.
    trap_hosts = _TrapHosts()
    for section, lines in sections:
        if section == "/interface vrrp":
            _parse_interface_vrrp(lines, vrrp_scratch)
    # Which interfaces are in a VRF: asked before any route is read.
    vrfs = _VRFMembers()
    vrfs.read(sections)

    for section, lines in sections:
        if section == "/system identity":
            _parse_system_identity(lines, intent)
        elif section == "/system clock":
            _parse_system_clock(lines, intent)
        elif section == "/ip dns":
            _parse_ip_dns(lines, servers)
        elif section == "/system ntp client":
            _parse_system_ntp(lines, servers)
        elif section == "/system ntp client servers":
            _parse_system_ntp_client_servers(lines, servers)
        elif section == "/interface ethernet":
            _parse_interface_ethernet(lines, iface_by_name, ethernet_names)
        elif section == "/interface vlan":
            _parse_interface_vlan(
                lines, iface_by_name, intent, vlan_ifaces, service_tagged,
                no_id,
            )
        elif section == "/interface bridge":
            _parse_interface_bridge(lines, iface_by_name)
        elif section == "/interface bonding":
            _parse_interface_bonding(lines, iface_by_name, intent, bonds_hashed)
        elif section == "/interface gre":
            _parse_interface_tunnel(lines, iface_by_name, "gre", tunnel_unread)
        elif section == "/interface eoip":
            _parse_interface_tunnel(lines, iface_by_name, "eoip", tunnel_unread)
        elif section == "/interface ipip":
            _parse_interface_tunnel(lines, iface_by_name, "ipip", tunnel_unread)
        elif section == "/interface vrrp":
            # Already handled in the pre-walk above.  The branch stays
            # in the dispatch so unknown ``/interface ...`` sections
            # don't silently fall through to a default handler.
            pass
        elif section == "/ip address":
            _parse_ip_address(lines, iface_by_name, vrrp_scratch, addresses_held_disabled)
        elif section == "/ipv6 address":              # GAP-EVPN-3
            _parse_ipv6_address(
                lines, iface_by_name, vrrp_scratch, addresses_held_disabled, made,
            )
        elif section in routes_left_out:
            # ``/ip route`` and ``/ipv6 route``: the same keys.
            _parse_ip_route(lines, intent, routes_left_out[section], vrfs)
        elif section == "/snmp":
            _parse_snmp_root(lines, intent, trap_hosts, service)
        elif section == "/snmp community":
            community_lines.extend(lines)
        elif section == "/user":
            user_lines.extend(lines)
        elif section == "/ip dhcp-client":
            clients.read(lines, iface_by_name, vrrp_scratch)
        elif section == "/ip dhcp-server":
            dhcp.servers.extend(lines)
        elif section == "/ip dhcp-server network":
            dhcp.networks.extend(lines)
        elif section == "/ip pool":
            dhcp.pools.extend(lines)
        elif section.startswith("/ip dhcp-server "):
            # Static leases, options, option sets and the like: none
            # is translated, and each is said (:class:`_DHCPServers`).
            dhcp.other.setdefault(section, []).extend(lines)
        elif section == "/radius":
            radius_left_out += _parse_radius(lines, intent)
        elif section == "/interface" and all(
            says_state_only(line, _parse_kv) for line in ticked(lines)
        ):
            # Read below, once every interface is known.
            pass
        elif lines:
            # No handler reads this menu: a row says so
            # (:func:`.._tier3_detection.unread_menu_rows`).  Up to
            # 0.8.2 it was in no output and no row.
            unread.append(section)
            if section == "/user group":
                group_lines.extend(lines)
            elif section in DIALLED_MENUS:
                note_a_client(section, map(_parse_kv, lines), lost)

    may_shut = shut_by_later_lines(sections, iface_by_name, vrrp_scratch, _parse_kv)
    if may_shut:
        intent.dropped_tier3_sections.append(may_be_shut_row(may_shut))
    intent.dropped_tier3_sections.extend(bridge_rows(sections, iface_by_name, _parse_kv))
    users_disabled, records_in_doubt, built_in = _parse_snmp_community(
        community_lines, intent, communities, users_limited,
    )
    if service.enabled and service.vrf != "main":
        communities.set_aside(ANSWERED_IN_ANOTHER_VRF)
    if intent.snmp is not None:
        intent.snmp.communities = communities.read()
    trap_hosts.read(intent)
    intent.dropped_tier3_sections.extend(communities.rows("/snmp community"))
    intent.dropped_tier3_sections.extend(
        _what_snmp_does_not_answer(intent, service, users_limited),
    )
    intent.dropped_tier3_sections.extend(records_in_doubt)
    if service.enabled:
        intent.dropped_tier3_sections.extend(built_in)
    if users_disabled:
        intent.dropped_tier3_sections.append(
            f"/snmp community: {users_disabled} SNMPv3 user(s) disabled on "
            "the source, so not in force; not translated"
        )
    _parse_user(user_lines, intent, _narrowed_groups(group_lines))
    intent.dropped_tier3_sections.extend(left_out_rows(
        [("disabled-radius", ("radius", "server"))] * radius_left_out,
        rest="disabled-radius",
    ))
    intent.dhcp_servers, dhcp_rows, dhcp_left_out = dhcp.read(vrfs)
    intent.dropped_tier3_sections.extend(dhcp_rows)
    intent.dropped_tier3_sections.extend(clients.rows())
    intent.dropped_tier3_sections.extend(
        left_out_rows([*dhcp_left_out, *clients.left_out], rest="disabled"),
    )
    for left_out in routes_left_out.values():
        intent.dropped_tier3_sections.extend(left_out.rows())
    intent.dropped_tier3_sections.extend(servers.read(intent))

    # VRRP post-pass — materialise scratch records into
    # CanonicalVRRPGroup entries on the parent interface.  Iterate in
    # insertion order so groups land on parents in the same order they
    # appeared in the source ``/interface vrrp`` section, keeping
    # render output deterministic.
    _materialise_vrrp_groups(
        {name: group for name, group in vrrp_scratch.items() if not vrfs.holds(name)},
        iface_by_name,
        not_stated=(
            VRRP_VERSION_NOT_STATED["mikrotik_routeros"]
            if intent.source_version.startswith("7.") else None
        ),
    )
    intent.dropped_tier3_sections.extend(left_out_rows(
        [*_vrrp_held_disabled(vrrp_scratch), *addresses_held_disabled],
        rest="disabled-address",
    ))
    intent.dropped_tier3_sections.extend(made.rows())
    intent.dropped_tier3_sections.extend(lost.rows())
    stay_routed(iface_by_name.values(), made.ports())
    intent.dropped_tier3_sections.extend(_vrrp_script_rows(vrrp_scratch))
    intent.dropped_tier3_sections.extend(_tunnel_rows(tunnel_unread))
    if bonds_hashed:
        intent.dropped_tier3_sections.append(hash_not_read_row(
            "/interface bonding transmit-hash-policy", bonds_hashed,
        ))
    vrf_rows = vrfs.rows(
        vrfs.on_a_member({name: iface_by_name[name].vlan_parent for name in vlan_ifaces}),
        iface_by_name.keys() | vrrp_scratch.keys(),
    )
    unread = [menu for menu in unread if not vrf_rows.get(menu)]
    for rows in vrf_rows.values():
        intent.dropped_tier3_sections.extend(rows)
    vrfs.leave_out(iface_by_name)
    _a_vlan_on_a_port_is_a_sub_interface(
        vlan_ifaces, iface_by_name, ethernet_names, intent,
    )
    intent.dropped_tier3_sections.extend(_a_vlan_on_a_vlan_is_two_tags(
        vlan_ifaces, service_tagged, no_id, iface_by_name, intent,
    ))
    intent.dropped_tier3_sections.extend(_rules_in_force_rows(sections))
    intent.dropped_tier3_sections.extend(unread_menu_rows(
        unread, in_no_menu=menus.in_no_menu, first_in_no_menu=menus.first_in_no_menu,
    ))
    _name_the_hardware(iface_by_name.values())

    # Order interfaces deterministically: ethernet ports first
    # (by natural-sort name), then bridges, then VLANs, then rest.
    intent.interfaces = _sort_interfaces(iface_by_name.values())

    logger.debug(
        "mikrotik_routeros parsed: hostname=%r ifaces=%d vlans=%d "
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


# ---------------------------------------------------------------------------
# Parser helpers
# ---------------------------------------------------------------------------


_COMMENT_RE = re.compile(r"^\s*#")
#: RouterOS release from the export header comment, e.g.
#: ``# 2026-04-21 20:35:02 by RouterOS 7.18.2`` → ``7.18.2`` (also matches
#: the older ``by RouterOS 6.48.6`` form).  Versions are 2-3 dotted
#: components; ``\d[\w.]*`` captures the whole token.
_VERSION_RE = re.compile(r"RouterOS[^\S\n]+(\d[\w.]*)", re.MULTILINE)


def _extract_version(raw: str) -> str:
    """Return the RouterOS release from the export header comment.

    Stored as :attr:`CanonicalIntent.source_version` (metadata).  The
    render path emits no version header (MikroTik is outside #297's
    same-vendor echo), but it DOES consume this value: ``_ros_major``
    gates the RouterOS-6 NTP render dialect on it (#299); and the parser
    says a DHCP server's default lease time is not established for a
    release other than RouterOS 7 (:class:`_DHCPServers`), and reads a
    DHCP client whose line does not say whether it is on by it
    (:class:`_DHCPClients`).  Returns
    ``""`` when the header comment is absent.
    """
    m = _VERSION_RE.search(raw)
    return m.group(1) if m else ""


def _join_continuations(raw: str) -> str:
    """*raw* with its RouterOS ``\\`` line continuations collapsed into
    single lines (:func:`_joined_lines`)."""
    return "\n".join(line for _, line in _joined_lines(raw))


def _joined_lines(raw: str) -> Iterator[tuple[int, str]]:
    """Each line of *raw* with its RouterOS ``\\`` continuations joined
    on, and the number (from 1) of the line of *raw* it begins on.

    A line that ends in a backslash (white space after it aside) goes
    on in the next one.  The backslash, the line break and the
    indentation of the next line are not part of the line, and nothing
    is put in their place: an ``export`` breaks a long line at any
    column -- between two words (``mtu=auto \\``), right after a key
    (``name=\\``), inside a quoted value, inside a word (``2.5G-\\``
    then ``baseT``) -- and indents the rest, and a device reads its own
    export back as it was before the break.  So white space before the
    backslash is kept (it is what parts two words), and the next line
    is joined on from its first character that is not white space.
    A line that is not continued is kept as it is, trailing white
    space included.  Whether a line is continued is asked of that line
    alone: a backslash the line before kept (``x="a\\\\"``, then a
    break) continues nothing.

    The text is whatever was pasted, and every line of it may end in
    a backslash.  So the line being joined is never copied while it
    grows: it is held as pieces, each with the offset it ends at.
    Built as one string -- ``buffer += ...; buffer = buffer.rstrip()[:-1]``
    -- each line cost the length of everything before it, and 3 MB of
    continued lines held a plan request for minutes.
    """
    pieces: list[str] = []
    ends: list[int] = []
    first = 0
    for number, line in enumerate(ticked(raw.splitlines()), start=1):
        if not pieces:
            first = number
        piece = line.lstrip() if pieces else line
        # Where this line ends once trailing white space is looked
        # past -- found without changing it, because a line that is
        # NOT continued keeps its trailing white space.
        stop = len(piece)
        while stop and piece[stop - 1].isspace():
            stop -= 1
        pieces.append(piece)
        if stop and piece[stop - 1] == "\\":
            # Drop the backslash and what follows it, keep the rest,
            # and keep joining.
            ends.append(stop - 1)
            continue
        ends.append(len(piece))
        yield first, "".join(p[:e] for p, e in zip(pieces, ends, strict=True))
        pieces, ends = [], []
    if pieces:
        yield first, "".join(p[:e] for p, e in zip(pieces, ends, strict=True))


#: The commands MikroTik's manual names as common to nearly all menus
#: ("Command Line Interface", General Commands:
#: https://help.mikrotik.com/docs/spaces/ROS/pages/328134/Command+Line+Interface
#: -- ``edit`` has an entry there and is not in its list).  The menu
#: path a line begins with ends before the first of them.
_GENERAL_COMMANDS = frozenset({
    "add", "comment", "disable", "edit", "enable", "export", "find", "get",
    "move", "print", "remove", "set",
})
#: A word of a menu path: a letter or a digit, then letters, digits and
#: hyphens (``/interface 6to4``, ``/ip dhcp-server``).  A word with any
#: other character (``=``, ``[``, a quote, a dot) is no menu's.
#: Anchored at both ends, so that no search of it starts again inside
#: the run it has just crossed.
_MENU_WORD_RE = re.compile(r"\A[a-zA-Z0-9][a-zA-Z0-9-]*\Z")
#: A word of a line: what lies between its white space.
_A_WORD_RE = re.compile(r"\S+")
#: The menus at the top of RouterOS's tree that its configurations are
#: seen to write (the first word of a menu's path), from the committed
#: RouterOS inputs; MikroTik's manual does not list them.  A line whose
#: path begins with another word is in no menu, and is counted in a
#: row that shows none of its text (:func:`_group_by_section`): any
#: text that is not a config has such lines, and ``/usr/bin/...`` is no
#: menu.  A word missing here costs a row its name, never the row.
_TOP_MENUS = frozenset({
    "caps-man", "certificate", "console", "disk", "interface", "ip", "ipv6",
    "log", "mpls", "port", "ppp", "queue", "radius", "routing", "snmp",
    "system", "tool", "user",
})


def _menu_and_command(line: str) -> tuple[str, str] | None:
    """The menu *line*, which begins with ``/``, names, as the parser's
    sections are named (``/ip address``), and the command after it:
    empty where the line is a menu's path alone.  ``None`` where its
    first word is no menu's (``/export``, ``/:put``): it names no menu.

    The words of a path are parted by white space or by ``/`` (MikroTik:
    "Each word in the path can be separated by space" or by "/", so
    ``/ip/address/add`` is ``/ip address add``), and the path ends
    before a general command (:data:`_GENERAL_COMMANDS`) or a word that
    is no menu's (:data:`_MENU_WORD_RE`); the command is the rest of the
    line from there, as the line has it.
    """
    path: list[str] = []
    for word in _A_WORD_RE.finditer(line):
        text = word.group()
        if word.start() == 0:
            text = text[1:]
        parts = text.split("/")
        for at, part in enumerate(parts):
            if not part:
                continue
            if part in _GENERAL_COMMANDS or not _MENU_WORD_RE.match(part):
                if not path:
                    return None
                return "/" + " ".join(path), "/".join(parts[at:]) + line[word.end():]
            path.append(part)
    if not path:
        return None
    return "/" + " ".join(path), ""


#: Menus whose later lines are read (:mod:`.later_lines`).
_LATER_LINES_COUNT = frozenset({"/user", "/snmp", "/snmp community"})

#: The menus below some.  Another word after the path of a menu of
#: :data:`_LATER_LINES_COUNT` that begins a command is a command cut
#: short.  After another path it stays a menu, which a row names.
_BELOW = {
    "/user": ("active", "aaa", "group", "settings", "ssh-keys"),
    "/snmp": ("community",),
    "/snmp community": (),
}


def _with_the_command(menu: str, command: str) -> tuple[str, str]:
    """*menu* and *command*, where the path took a command that is cut
    short (``/user dis ops``) for the name of a menu, or the name of a
    menu is cut short itself (``/snmp comm``)."""
    for above, below in _BELOW.items():
        if menu.startswith(above + " "):
            word, _, rest = menu[len(above) + 1:].partition(" ")
            meant = [name for name in below if len(word) > 2 and name.startswith(word)]
            if len(meant) == 1:
                menu = f"{above} {meant[0]} {rest}".rstrip()
            elif (
                above in _LATER_LINES_COUNT and begins_a_command(word.lower())
                # `/snmp c` may be `community` as well: a row names it.
                and not (above == "/snmp" and "community".startswith(word))
            ):
                return above, f"{word} {rest} {command}".rstrip()
    return menu, command


#: What parts a line into commands, and what can hold a ``;`` that does not.
_A_PART_RE = re.compile(r'"(?:\\.|[^"\\])*+"|[;"(){}\[\]]')


def _commands_of(line: str) -> list[str]:
    """The commands of *line*, which a ``;`` ends as a line break does
    (MikroTik, "Scripting"), outside quotes and brackets.  A line with a
    quote that is not closed is one command."""
    commands, start, depth = [], 0, 0
    for part in _A_PART_RE.finditer(line):
        text = part.group()
        if text == '"':
            return [line]
        if text == ";" and depth <= 0:
            commands.append(line[start:part.start()].strip())
            start = part.end()
        elif text in "({[":
            depth += 1
        elif text in ")}]":
            depth -= 1
    commands.append(line[start:].strip())
    return [command for command in commands if command]


#: The menus whose lines are rules that filter by being there.
_RULE_MENUS = (
    "/ip firewall filter", "/ip firewall raw",
    "/ipv6 firewall filter", "/ipv6 firewall raw",
    "/interface bridge filter",
)


def _rules_in_force_rows(sections: list[tuple[str, list[str]]]) -> list[str]:
    """The rows that say how many rules of each of :data:`_RULE_MENUS`
    are in force, beside the row the menu has for being read by nothing.
    A rule added with ``disabled=yes`` is not in force; a later ``set``
    does not say which rule it changes, and none is counted out for it."""
    counts = dict.fromkeys(_RULE_MENUS, 0)
    for menu, lines in ticked(sections):
        if menu in counts:
            counts[menu] += sum(
                line.split(None, 1)[:1] == ["add"] and _parse_kv(line).get("disabled") != "yes"
                for line in ticked(lines)
            )
    return filter_rows(rules_in_force(menu, count) for menu, count in counts.items() if count)


class _Menus(NamedTuple):
    """The lines of a RouterOS text by the menu they are in
    (:func:`_group_by_section`)."""

    #: Each menu with its lines, in the order they come; one entry for
    #: each run of lines of one menu.
    groups: list[tuple[str, list[str]]]
    #: How many lines are in no menu, and the number of the first.
    in_no_menu: int
    first_in_no_menu: int


def _group_by_section(raw: str) -> _Menus:
    """The lines of *raw* by the menu each is in.

    A line that is a menu's path alone (``/ip address``) moves the
    current menu there, and the lines after it are that menu's.  A line
    that begins with a menu's path and goes on with a command
    (``/ip address add address=...``) is that command in that menu,
    and leaves the current menu where it was: MikroTik's CLI takes
    such a line "to execute commands from other menu levels without
    changing the current level" ("Command Line Interface"), and
    ``export terse`` prints every line so ("full commands on separate
    lines, each including the corresponding menu path",
    "Configuration Management").  Up to 0.8.2 such a line was read as
    a line of the menu above it, or not at all before the first menu,
    so an export's hostname and users written that way were in no
    output.  Each command is given to its menu without the path, as
    the usual export prints it under the menu's line.

    A line of several commands (:func:`_commands_of`) is as many lines.
    One that gives no path is in the menu of the command before it on
    the line: no page read says whether the router takes it there or in
    the current menu.  Where the two are not one menu, and either is of
    :data:`_LATER_LINES_COUNT`, that menu is given the line in braces: a
    form its reader does not take, so what may limit a record closes.
    (After a command of ``/snmp`` it is that menu's as it stands.)

    A line before the first menu is in no menu, and so is a line that
    begins with ``/`` and names no menu (:func:`_menu_and_command`) or
    a menu whose first word is not one of :data:`_TOP_MENUS`; such a
    line is counted.  A path alone of such a menu is a menu too, and
    the lines after it are in no menu: read as the lines of the menu
    above it, ``/container`` and then ``add ...`` would have been read
    as an address.  A comment and an empty line are in none and are
    not counted.
    """
    groups: list[tuple[str, list[str]]] = []
    current: str | None = None
    in_no_menu = 0
    first_in_no_menu = 0
    for number, line in _joined_lines(raw):
        stripped = line.rstrip()
        if not stripped or _COMMENT_RE.match(stripped):
            continue
        menu = current
        for command in _commands_of(stripped) if ";" in stripped else (stripped,):
            if command.startswith("/"):
                named = _menu_and_command(command)
                if named is None:
                    menu = None
                else:
                    menu, command = _with_the_command(*named)
                    if menu[1:].split(" ", 1)[0] not in _TOP_MENUS:
                        menu = None
                    if not command:
                        current = menu
                        if menu is not None:
                            groups.append((menu, []))
                            continue
            elif menu != current and not command.startswith("add "):
                either = _LATER_LINES_COUNT & {menu, current} - ({"/snmp"} & {menu})
                groups.extend((place, ["{ " + command + " }"]) for place in sorted(either))
                if menu in either:
                    continue
            if menu is None:
                in_no_menu += 1
                first_in_no_menu = first_in_no_menu or number
                continue
            if groups and groups[-1][0] == menu:
                groups[-1][1].append(command)
            else:
                groups.append((menu, [command]))
    return _Menus(groups, in_no_menu, first_in_no_menu)


_KV_RE = re.compile(
    r"""
    (?<![\w\-])       # a key starts where one can: not inside a longer word
    ([\w\-]+)             # key
    =
    (                     # value:
        "(?:\\.|[^"\\])*+" #  double-quoted string (spans \" / \\ escapes), OR
      | [^\s]+            #   bare token (no spaces)
    )
    """,
    re.VERBOSE,
)


def _parse_kv(line: str) -> dict[str, str]:
    """Parse ``key=value`` pairs from a single command line.

    Handles quoted values with spaces.  Unquotes the result so the
    caller gets the raw value.  Ignores the leading verb
    (``add``/``set``/``remove``) and any ``[ find ... ]`` predicate.
    """
    pairs: dict[str, str] = {}
    for m in _KV_RE.finditer(line):
        key = m.group(1)
        val = m.group(2)
        if len(val) >= 2 and val.startswith('"') and val.endswith('"'):
            # Strip the surrounding quotes, then reverse the render-side
            # escaping (``\\`` → ``\``, ``\"`` → ``"``) so a comment /
            # name containing either character round-trips byte-stable.
            val = _unescape(val[1:-1])
        pairs[key] = val
    return pairs


#: An escape in a string: a run of hex escapes (``\C3\A9``, group 1),
#: or a backslash and the character after it (group 2).  MikroTik,
#: "Scripting" (https://help.mikrotik.com/docs/spaces/ROS/pages/47579229/Scripting):
#: ``\xx`` is "a print character from hex value.  Hex numbers should
#: use capital letters" -- so ``\a`` is the bell and ``\A1`` a byte.
#: The run is possessive (``++``): a repeat of a group keeps a record
#: of every time round, and nothing after the run needs one given back.
_AN_ESCAPE = re.compile(r"((?:\\[0-9A-F]{2})++)|\\(.)", re.DOTALL)

#: The escapes of a letter, from the same table: ``\n``, ``\r``,
#: ``\t``, ``\v``, ``\f``, ``\a`` (bell), ``\b`` (backspace) and ``\_``
#: (a space).  The page gives ``\f`` as "form feed (0xFF)", a name and a
#: number that disagree; it is read as the form feed.  A line break and
#: a control character are the pipeline's to mend, and it says where
#: (:mod:`netcanon.migration._one_line`).  Any other character after a
#: backslash is itself (``\"``, ``\\``, ``\$``, ``\?``).
_A_LETTER_ESCAPE = {
    "n": "\n", "r": "\r", "t": "\t", "v": "\x0b", "f": "\x0c",
    "a": "\x07", "b": "\x08", "_": " ",
}


def _bytes_read(written: str) -> str:
    """The text a run of hex escapes (``\\C3\\A9\\41``) stands for.

    RouterOS keeps a string as bytes, and an export writes each byte
    outside printable ASCII as an escape; the text does not say which
    encoding the bytes are in.  A run of bytes below 0x80 is those
    characters; a run of bytes above it is read as UTF-8, and where it
    is not UTF-8 (a comment typed in Windows-1251, say) it is kept as
    written -- the escapes, as the export has them -- rather than read
    in a guessed encoding."""
    out: list[str] = []
    escapes = written.split("\\")[1:]
    for _, run in groupby(escapes, key=lambda escape: escape[0] in "89ABCDEF"):
        piece = list(run)
        try:
            out.append(bytes.fromhex("".join(piece)).decode("utf-8"))
        except UnicodeDecodeError:
            out.append("".join(f"\\{escape}" for escape in piece))
    return "".join(out)


def _an_escape_read(m: re.Match[str]) -> str:
    if m.group(1) is not None:
        return _bytes_read(m.group(1))
    return _A_LETTER_ESCAPE.get(m.group(2), m.group(2))


def _unescape(value: str) -> str:
    """The text a RouterOS string stands for, its quotes taken off.

    Reads each escape of MikroTik's table (see :data:`_AN_ESCAPE`):
    ``\\\\``, ``\\"`` and ``\\$`` -- the escapes
    :func:`~netcanon.migration.codecs.mikrotik_routeros.render._escape`
    writes -- are the character; ``\\_`` a space; ``\\t`` a tab;
    ``\\n``, ``\\r``, ``\\v`` and ``\\f`` a line break; ``\\a`` and
    ``\\b`` the bell and the backspace; a run of hex escapes the text
    its bytes are in UTF-8 (:func:`_bytes_read`).  A line break and a
    control character are in the tree as the export means them, and
    the pipeline writes each run as a space and says where
    (:mod:`netcanon.migration._one_line`).  A trailing lone backslash
    is kept as it is.

    Up to 0.7.7 a backslash took the character after it whatever it
    was, so ``\\C3\\A9`` was read as ``C3A9`` and ``\\n`` as ``n``."""
    return _AN_ESCAPE.sub(_an_escape_read, value)


# Cross-vendor render path emits ``[ find name=X ]`` against the
# canonical name when no ``default_name`` was tracked; we need to
# accept both forms on the parse side so round-trips don't drop the
# row.  Either value may be quoted (``[ find name="ge-0/0/1 x" ]``):
# group 1 is a string, read through :func:`_unescape`, group 2 a bare
# value.  The string's repeat is possessive, as :data:`_KV_RE`'s is.
_FIND_DEFAULT_NAME_RE = re.compile(
    r'\[\s*find\s+default-name=(?:"((?:\\.|[^"\\])*+)"|(\S+?))\s*\]'
)
_FIND_NAME_RE = re.compile(
    r'\[\s*find\s+name=(?:"((?:\\.|[^"\\])*+)"|(\S+?))\s*\]'
)


def _found(m: re.Match[str]) -> str:
    """The value a ``[ find ... ]`` match names, unquoted."""
    return _unescape(m.group(1)) if m.group(1) is not None else m.group(2)


def _parse_system_identity(lines: list[str], intent: CanonicalIntent) -> None:
    for line in ticked(lines):
        if line.startswith("set"):
            kv = _parse_kv(line)
            if "name" in kv:
                intent.hostname = kv["name"]
                return


def _parse_system_clock(lines: list[str], intent: CanonicalIntent) -> None:
    """Read the zone of ``/system clock``
    (:mod:`netcanon.migration._time_zones`).

    ``time-zone-name`` is a name of the tz database, or ``manual``,
    which "applies the GMT offset and daylight saving period configured
    in /system/clock/manual" -- not read, and said.  With
    ``time-zone-autodetect=yes`` the router finds its zone from its
    public address at startup, which is not translated, and said; the
    name the config states is.  The last line that states each wins.
    """
    named: str | None = None
    detects = False
    for line in ticked(lines):
        if not line.startswith("set"):
            continue
        kv = _parse_kv(line)
        if "time-zone-name" in kv:
            named = kv["time-zone-name"]
        if "time-zone-autodetect" in kv:
            detects = kv["time-zone-autodetect"] == "yes"
    if named is not None:
        zone = zone_name(named)
        intent.timezone = zone or ""
        if zone is None:
            intent.dropped_tier3_sections.append(unread_zone_row(
                "system clock time-zone-name",
                "manual, the offset and daylight saving of /system clock "
                "manual, which are not read" if named == "manual"
                else "not a name of the tz database",
            ))
    if detects:
        intent.dropped_tier3_sections.append(
            "system clock time-zone-autodetect=yes: the router finds its "
            "zone from its public address at startup -- detection is not "
            "translated"
        )


# RouterOS "no server configured" markers: an empty string (``servers=""``,
# ``server-dns-names=""``) and the ``0.0.0.0`` unset sentinel RouterOS 6
# writes into ``primary-ntp``/``secondary-ntp`` when a slot is unconfigured.
_NTP_UNSET_TOKENS = frozenset({"", "0.0.0.0"})


def _server_and_vrf(written: str) -> tuple[str, str | None]:
    """The address of a server as a list of servers writes it, and the
    VRF named after its ``@`` (``None`` where it names none).

    An upstream server of ``/ip dns`` or of the NTP client is an
    address and, after an ``@``, the VRF it is reached in.  MikroTik,
    ``ip/dns`` (https://manual.mikrotik.com/docs/7.25/cli-reference/ip/dns/):
    "Upstream DNS servers, IPv4 or IPv6 addresses, optionally with
    ``@<vrf>`` to reach a server in another VRF", and "Upstream servers
    without a VRF suffix are reached through the main routing table" --
    the resolver's own ``vrf=`` is where it answers clients, and is not
    read.  The NTP client's servers take the same suffix
    (https://manual.mikrotik.com/docs/7.25/cli-reference/system/ntp/client/).
    """
    address, at, vrf = written.rpartition("@")
    return (address, vrf) if at else (written, None)


class _Servers:
    """The DNS and NTP servers of the parse, each with the VRF its line
    names, read once the whole file has been: the NTP client's ``vrf=``
    -- the "VRF used for communication with the servers.  Default:
    main" -- is for every server of the client, those of ``/system ntp
    client servers`` included, in whichever order the sections come.

    The tree has no VRF for a server, and every renderer writes one in
    the target's global table, so a server reached in another VRF is
    left out and counted (:func:`.._helpers.server_elsewhere_rows`).
    On a client whose ``vrf=`` is not ``main`` every server is, one
    written ``<address>@main`` included: which VRF the client uses for
    that one is not established.
    """

    def __init__(self) -> None:
        self.dns: list[tuple[str, str | None]] = []
        self.ntp: list[tuple[str, str | None]] = []
        self.ntp_vrf = _MAIN_TABLE

    def set_dns(self, written: str) -> None:
        """A ``servers=`` of ``/ip dns``: the whole list, as ``set``
        makes it."""
        self.dns = [
            _server_and_vrf(s.strip()) for s in written.split(",") if s.strip()
        ]

    def add_ntp(self, candidates: Iterable[str]) -> None:
        """The tokens one NTP line gave, but the unset markers.  The RouterOS 6
        (``primary-ntp=``/``secondary-ntp=``/``server-dns-names=``), the
        RouterOS 7 inline (``servers=A,B``) and the RouterOS 7 subsection
        (``/system ntp client servers``) forms all merge into one list."""
        for raw in candidates:
            token = raw.strip()
            if token not in _NTP_UNSET_TOKENS:
                self.ntp.append(_server_and_vrf(token))

    def read(self, intent: CanonicalIntent) -> list[str]:
        """Put the servers of the main table on *intent*, the NTP
        servers each once and in order; the rows that count the others
        (each address in a VRF once).

        The NTP servers are made once, after the last line, through one
        :class:`.._helpers.Uniques`.  (The list and a set of it used to
        be made again for every line: 32,000 ``add address=`` lines took
        24 seconds.)
        """
        dns_elsewhere: set[tuple[str, str]] = set()
        for address, vrf in ticked(self.dns):
            if not address:
                continue
            if vrf is None or vrf == _MAIN_TABLE:
                intent.dns_servers.append(address)
            else:
                dns_elsewhere.add((vrf, address))
        ntp_elsewhere: set[tuple[str, str]] = set()
        once = Uniques()
        for address, vrf in ticked(self.ntp):
            if not address:
                continue
            if self.ntp_vrf != _MAIN_TABLE:
                ntp_elsewhere.add((vrf if vrf not in (None, _MAIN_TABLE) else self.ntp_vrf, address))
            elif vrf is None or vrf == _MAIN_TABLE:
                once.add(intent.ntp_servers, address)
            else:
                ntp_elsewhere.add((vrf, address))
        return [
            *server_elsewhere_rows(
                "/ip dns", len(dns_elsewhere), "servers=<address>@<vrf>",
            ),
            *server_elsewhere_rows(
                "/system ntp client", len(ntp_elsewhere),
                "<address>@<vrf>, or vrf=<name> other than main",
            ),
        ]


def _parse_ip_dns(lines: list[str], servers: _Servers) -> None:
    """Parse ``/ip dns``: its ``servers=``.  RouterOS has no ``/system
    dns``; an output of this renderer up to 0.7.7 wrote one, which no
    device takes."""
    for line in ticked(lines):
        if line.startswith("set"):
            kv = _parse_kv(line)
            if "servers" in kv:
                servers.set_dns(kv["servers"])


def _parse_system_ntp(lines: list[str], servers: _Servers) -> None:
    """Parse the ``/system ntp client`` ``set`` line across RouterOS versions.

    RouterOS 7 uses ``servers=A,B`` (a comma list); RouterOS 6 uses
    ``primary-ntp=A`` / ``secondary-ntp=B`` (IP literals) plus
    ``server-dns-names=`` (a comma list of hostnames).  Union every form
    so a v6 export no longer silently loses its NTP servers.  A
    ``vrf=`` is the client's, for every server (:class:`_Servers`).
    """
    for line in ticked(lines):
        if not line.startswith("set"):
            continue
        kv = _parse_kv(line)
        if "vrf" in kv:
            servers.ntp_vrf = kv["vrf"]
        candidates: list[str] = []
        if "servers" in kv:                            # RouterOS 7 inline
            candidates.extend(kv["servers"].split(","))
        for key in ("primary-ntp", "secondary-ntp"):   # RouterOS 6 IP literals
            if key in kv:
                candidates.append(kv[key])
        if "server-dns-names" in kv:                   # RouterOS 6 hostnames
            candidates.extend(kv["server-dns-names"].split(","))
        servers.add_ntp(candidates)


def _parse_system_ntp_client_servers(lines: list[str], servers: _Servers) -> None:
    """Parse the RouterOS 7 ``/system ntp client servers`` subsection.

    RouterOS 7 moved NTP servers out of the ``set`` line into a dedicated
    subsection of ``add address=X`` rows (each an IP literal or a
    hostname).  Merge them with anything the ``set`` line produced.
    """
    for line in ticked(lines):
        if not line.startswith("add"):
            continue
        kv = _parse_kv(line)
        if "address" in kv:
            servers.add_ntp([kv["address"]])


def _parse_interface_ethernet(
    lines: list[str],
    iface_by_name: dict[str, CanonicalInterface],
    ethernet_names: set[str],
) -> None:
    """Parse ``set [ find default-name=etherN ] ...`` tweaks.

    Real RouterOS configs routinely rename ports for descriptive
    purposes — e.g. ``set [ find default-name=ether2 ] name="Access
    Point"``.  When that happens, the RENAMED name (``Access Point``)
    is how the rest of the config references the port (in
    ``/interface bridge port interface=...``, ``/queue interface``,
    ``/ip address interface=``, etc.).  The canonical must therefore
    track the renamed name as ``CanonicalInterface.name``, with the
    original factory default-name preserved on ``default_name`` so
    the renderer can reconstruct the ``set [ find default-name=X ]``
    lookup.
    """
    for line in ticked(lines):
        if not line.startswith("set"):
            continue
        # Two find-clause forms accepted: ``[ find default-name=X ]``
        # (the MikroTik factory-port lookup) and ``[ find name=X ]``
        # (the cross-vendor render path's fallback when no
        # ``default_name`` was tracked).  The latter never sets
        # ``default_name`` on the resulting CanonicalInterface,
        # preserving round-trip equality for sources like Junos
        # ``ge-0/0/1`` or OPNsense ``wan`` whose names don't match
        # the MikroTik factory shape.
        fm = _FIND_DEFAULT_NAME_RE.search(line)
        nm = _FIND_NAME_RE.search(line) if fm is None else None
        if fm is None and nm is None:
            continue
        if fm is not None:
            default_name = _found(fm)
            canonical_default = default_name
        else:
            default_name = ""
            canonical_default = _found(nm)
        kv = _parse_kv(line)
        canonical_name = kv.get("name", canonical_default)
        ethernet_names.add(canonical_name)
        iface = iface_by_name.get(canonical_name)
        if iface is None:
            # Only the ``default-name=`` form implies the iface is a
            # MikroTik factory ethernet port - that's the find clause
            # that only resolves on a real device.  The ``name=`` form
            # is the cross-vendor fallback and carries no such
            # implication; defer to ``_infer_iface_type_from_name`` so
            # an iface named ``eth3_vlan1`` (created by ``/ip address``
            # in the first pass with empty ``interface_type``) doesn't
            # gain a synthetic type on the second pass.
            inferred_type = (
                "ianaift:ethernetCsmacd"
                if fm is not None
                else _infer_iface_type_from_name(canonical_name)
            )
            iface = CanonicalInterface(
                name=canonical_name,
                default_name=default_name,
                interface_type=inferred_type,
            )
            iface_by_name[canonical_name] = iface
        else:
            # Merge default_name if we hadn't captured it yet.
            if not iface.default_name and default_name:
                iface.default_name = default_name
        if "comment" in kv:
            iface.description = kv["comment"]
        if "disabled" in kv:
            iface.enabled = kv["disabled"].lower() == "no"
        if "mtu" in kv:
            try:
                iface.mtu = int(kv["mtu"])
            except ValueError:
                pass


def _parse_interface_vlan(
    lines: list[str],
    iface_by_name: dict[str, CanonicalInterface],
    intent: CanonicalIntent,
    vlan_ifaces: dict[str, tuple[int, list[CanonicalVlan]]],
    service_tagged: set[str],
    no_id: dict[str, None],
) -> None:
    """Parse ``add ... vlan-id=N name=X ...`` VLAN interface definitions.

    Each is read as a VLAN interface with a VLAN of its tag, and its
    tag and that VLAN are kept in *vlan_ifaces* by its name: one whose
    parent is a port is a sub-interface instead, and one whose parent
    is a VLAN interface a second tag, which is decided when the whole
    config has been read (:func:`_a_vlan_on_a_port_is_a_sub_interface`,
    :func:`_a_vlan_on_a_vlan_is_two_tags`).  One that says
    ``use-service-tag=yes`` is put in *service_tagged*, and one whose
    ``vlan-id=`` is no VLAN id (0, 4095, a word) in *no_id*, with a
    record of its own that its addresses land on: it is left out
    with them when the whole config has been read.  Read for its
    number, a ``vlan-id=0`` made a VLAN of id 0 and the whole config
    was refused.

    A line with no ``vlan-id=`` is the default, 1: "vlan-id (integer:
    1..4094; Default: 1)" (MikroTik, "VLAN"), and an export prints no
    default ("By default, the export command writes only user-edited
    configuration, RouterOS defaults are omitted", MikroTik,
    "Configuration Management").  Such a line was passed over, and the
    VLAN interface was in no output while its addresses were written
    on its name, in a job that said ``completed``.
    """
    for line in ticked(lines):
        if not line.startswith("add"):
            continue
        kv = _parse_kv(line)
        name = kv.get("name")
        if not name:
            continue
        # No ``vlan-id=``: the default, 1 (the docstring).  One with
        # nothing after it is stated and is no VLAN id, and is left out
        # with the others.
        vlan_id_str = kv.get("vlan-id")
        if vlan_id_str is None:
            vlan_id_str = "" if _states_an_empty_vlan_id(line) else "1"
        vlan_id = a_tag(vlan_id_str)
        if vlan_id is None:
            no_id[name] = None
            iface_by_name.setdefault(
                name,
                CanonicalInterface(name=name, interface_type="ianaift:l3ipvlan"),
            )
            continue
        iface = iface_by_name.setdefault(
            name,
            CanonicalInterface(
                name=name,
                interface_type="ianaift:l3ipvlan",
            ),
        )
        if "comment" in kv:
            iface.description = kv["comment"]
        # The interface it rides on: a bridge, a port, a bond.  Kept as
        # the config states it, so that it is written back on the same
        # parent rather than on one the renderer would have to choose.
        if kv.get("interface"):
            iface.vlan_parent = kv["interface"]
        # "IEEE 802.1ad compatible Service Tag" (MikroTik, "VLAN"):
        # not an 802.1Q tag.  An export prints ``use-service-tag=no``
        # for one that is not.
        if kv.get("use-service-tag", "").lower() == "yes":
            service_tagged.add(name)
        # Disabled flag (defaults to enabled if not present).
        if "disabled" in kv:
            iface.enabled = kv["disabled"].lower() == "no"
        # The VLAN interface's layer-3 MTU (default 1500), which the
        # renderer writes.
        if "mtu" in kv:
            try:
                iface.mtu = int(kv["mtu"])
            except ValueError:
                pass
        # Also record in intent.vlans so the VLAN database is complete.
        # Use the IFACE name as the canonical VLAN name (not the
        # comment) — the render path's `_vlan_id_for` lookup matches
        # iface.name -> vlans[*].name, so keeping those in sync is
        # essential for round-trip stability.  The comment (a human-
        # readable label like "Management" or "Cluster") goes onto the
        # VLAN's description field instead.
        vlan = CanonicalVlan(
            id=vlan_id,
            name=name,
            description=kv.get("comment", ""),
        )
        intent.vlans.append(vlan)
        made = vlan_ifaces.setdefault(name, (vlan_id, []))[1]
        made.append(vlan)
        vlan_ifaces[name] = (vlan_id, made)


def _states_an_empty_vlan_id(line: str) -> bool:
    """Whether *line* holds ``vlan-id=`` with nothing after it.

    :func:`_parse_kv` reads no empty value, so such a key is not in what
    it returns.  The pairs it does read are taken out first, so that a
    ``vlan-id=`` inside a quoted value (a comment) is not the line's
    own.
    """
    return "vlan-id=" in _KV_RE.sub(" ", line).split()


#: What a parent read as a port is typed, by its kind.
_TYPE_OF_A_PORT = {
    "physical": "ianaift:ethernetCsmacd",
    "lag": "ianaift:ieee8023adLag",
}


def _a_vlan_on_a_port_is_a_sub_interface(
    vlan_ifaces: dict[str, tuple[int, list[CanonicalVlan]]],
    iface_by_name: dict[str, CanonicalInterface],
    ethernet_names: set[str],
    intent: CanonicalIntent,
) -> None:
    """A VLAN interface whose ``interface=`` is a port or a bond is a
    routed sub-interface of it.

    ``add interface=ether3 name=gn-mgmt vlan-id=11`` tags the frames
    of one interface on ``ether3``, and only there: a VLAN interface
    with the same id on ``ether4`` is another interface, not the same
    VLAN.  So its tag is its own (``dot1q_vlan``), it is typed as its
    port is, and it makes no VLAN record -- the form a sub-interface
    has in the tree, from every parser that reads one
    (``GigabitEthernet0/1.10``, ``ge-0/0/1 unit 10``).  Read as a
    VLAN interface, it was an SVI and a VLAN no port carried on every
    target that has the two: ``interface Vlan11`` on IOS-XE, ``irb.11``
    on Junos, and nothing on the port.

    One on a bridge stays a VLAN interface with its VLAN: the bridge
    carries VLANs, and the VLAN interface is the bridge's own address
    in one.  So does one on what is neither (a wireless interface, a
    tunnel, another VLAN interface, a name the config does not
    define and that is no port's): the tree has nothing better for
    it.  A parent is a port by its record where the config has one
    that gives its kind; by ``/interface ethernet``, which sets
    things on ports alone, where that section names it (a port an
    operator renamed, or one another vendor's config named); and
    otherwise by its name (a compact ``export`` prints no line for a
    port it left at its defaults).  Decided here, after every
    section: the one that says what the parent is may come after
    ``/interface vlan``.
    """
    taken_out: set[int] = set()
    for name, (tag, made) in ticked(vlan_ifaces.items()):
        iface = iface_by_name[name]
        parent = iface.vlan_parent
        if not parent or parent == name:
            continue
        record = iface_by_name.get(parent)
        # A record another section made for a name it only refers to
        # (``/ip address``) may say nothing of its kind.
        if record is not None and record.interface_type:
            port_type = (
                record.interface_type
                if record.interface_type in _TYPE_OF_A_PORT.values()
                and record.dot1q_vlan is None
                else None
            )
        elif parent in ethernet_names:
            port_type = _TYPE_OF_A_PORT["physical"]
        else:
            port_type = _TYPE_OF_A_PORT.get(classify_port_name(parent).kind)
        if port_type is None:
            continue
        iface.interface_type = port_type
        iface.dot1q_vlan = tag
        taken_out.update(id(vlan) for vlan in made)
    if taken_out:
        intent.vlans = [vlan for vlan in intent.vlans if id(vlan) not in taken_out]


def _a_vlan_on_a_vlan_is_two_tags(
    vlan_ifaces: dict[str, tuple[int, list[CanonicalVlan]]],
    service_tagged: set[str],
    no_id: dict[str, None],
    iface_by_name: dict[str, CanonicalInterface],
    intent: CanonicalIntent,
) -> list[str]:
    """A VLAN interface on a sub-interface of a port is a sub-interface
    of that port that matches two 802.1Q tags; a tag the tree has no
    form for is left out, and said.

    "In RouterOS, Q-in-Q can be configured by adding one VLAN
    interface over another" (MikroTik, "VLAN"): ``add interface=ether1
    name=vlan1 vlan-id=11`` and ``add interface=vlan1 name=vlan2
    vlan-id=12`` send two tags, 11 and 12, on ``ether1``.  So the
    second is typed as its port is, with the tag of the first outside
    (``dot1q_vlan``) and its own inside (``dot1q_inner_vlan``), and
    its parent is the PORT, as for one tag: the tree of a sub-interface
    of two tags from every parser that reads one
    (``GigabitEthernet0/1.1100``, ``encapsulation dot1Q 100
    second-dot1q 200``).  The renderer puts it back on the
    sub-interface of the port with its outer tag.  Read as a VLAN
    interface of one tag, it was an SVI of its inner tag and a VLAN no
    port carried, in jobs that said ``completed``.

    Both tags are 802.1Q: a tag that says ``use-service-tag=yes`` is
    an 802.1ad service tag, which the tree's tags are not, and a VLAN
    interface on a VLAN interface that is not one 802.1Q tag on a port
    or a bond (one on a bridge's VLAN interface, a third tag) has no
    form in the tree.  Each such interface is left out, with its VLAN
    record and its addresses, and a row says which
    (:data:`_LEFT_OUT_TAGS`), a few named and the rest counted.  So
    is one whose ``vlan-id=`` is no VLAN id (*no_id*), and a VLAN
    interface on it.  A
    route or a DHCP server that names it keeps the name, as one that
    names any interface the tree does not have does.  Read as one
    tag, it was another interface on every target.

    Decided on what :func:`_a_vlan_on_a_port_is_a_sub_interface`
    made, so the order of the config's lines decides nothing: a tag on
    a VLAN interface that this pass gives a second tag is a third.

    Returns:
        The rows of ``dropped_tier3_sections``, one for each reason
        that has an interface.
    """
    one_tag = {
        name for name in vlan_ifaces
        if iface_by_name[name].dot1q_vlan is not None
    }
    left_out: dict[str, list[str]] = {reason: [] for reason in _LEFT_OUT_TAGS}
    left_out["id"] = list(no_id)
    two_tags: list[str] = []
    for name in ticked(vlan_ifaces):
        if name in no_id:
            continue
        parent = iface_by_name[name].vlan_parent
        if name in service_tagged and (name in one_tag or parent in vlan_ifaces):
            left_out["service"].append(name)
        elif parent != name and (parent in vlan_ifaces or parent in no_id):
            if parent in one_tag and parent not in service_tagged:
                two_tags.append(name)
            else:
                left_out["stack"].append(name)
    for name in ticked(two_tags):
        iface = iface_by_name[name]
        outer = iface_by_name[iface.vlan_parent]
        iface.interface_type = outer.interface_type
        iface.dot1q_vlan, iface.dot1q_inner_vlan = outer.dot1q_vlan, vlan_ifaces[name][0]
        iface.vlan_parent = outer.vlan_parent
    gone = {id(vlan) for name in two_tags for vlan in vlan_ifaces[name][1]}
    for names in left_out.values():
        for name in names:
            if name in vlan_ifaces:
                gone.update(id(vlan) for vlan in vlan_ifaces[name][1])
            iface_by_name.pop(name, None)
    if gone:
        intent.vlans = [vlan for vlan in intent.vlans if id(vlan) not in gone]
    return [
        f"/interface vlan {a_few_named(names)}: {_LEFT_OUT_TAGS[reason]} "
        f"-- not one 802.1Q tag and at most one inner tag, so the "
        f"interface is not translated"
        for reason, names in left_out.items() if names
    ]


#: Why a VLAN interface is left out (:func:`_a_vlan_on_a_vlan_is_two_tags`).
_LEFT_OUT_TAGS = {
    "id": "vlan-id= a number that is no VLAN id, 1 to 4094",
    "service": "use-service-tag=yes, an 802.1ad service tag",
    "stack": (
        "interface= a VLAN interface that is not one 802.1Q tag on a "
        "port or a bond"
    ),
}


def _parse_interface_bridge(
    lines: list[str],
    iface_by_name: dict[str, CanonicalInterface],
) -> None:
    """Parse bridge interface definitions (just record existence + name)."""
    for line in ticked(lines):
        if not line.startswith("add"):
            continue
        kv = _parse_kv(line)
        name = kv.get("name")
        if not name:
            continue
        iface = iface_by_name.setdefault(
            name,
            CanonicalInterface(
                name=name,
                interface_type="ianaift:bridge",
            ),
        )
        if "comment" in kv:
            iface.description = kv["comment"]
        # Admin-state — a bridge/loopback added with ``disabled=yes`` is
        # shut; mirror the ethernet/vlan handlers so a disabled loopback
        # round-trips instead of silently coming back up.
        if "disabled" in kv:
            iface.enabled = kv["disabled"].lower() == "no"


def _parse_interface_bonding(
    lines: list[str],
    iface_by_name: dict[str, CanonicalInterface],
    intent: CanonicalIntent,
    hashed: dict[str, None],
) -> None:
    """Parse ``/interface bonding`` section into :class:`CanonicalLAG`
    records plus a synthetic LAG interface.

    Expected shape::

        /interface bonding
        add name=bond1 slaves=ether1,ether2 mode=802.3ad

    ``mode`` values (:mod:`netcanon.migration._bonds`):
        802.3ad -> LACP (canonical "active")
        active-backup / balance-tlb / balance-alb -> "active-backup"
            (MikroTik: balance-tlb needs no switch configuration; Linux
            bonding: none of the three does)
        balance-rr / balance-xor / broadcast, and no ``mode`` (the
            default is balance-rr) -> "static"
    and each is read with how it spreads its traffic (``balancing``):
    balance-rr (and no ``mode``) round-robin, broadcast broadcast,
    balance-tlb and balance-alb transmit- and adaptive-load-balance,
    the rest hash.  Up to 0.8.2 the second half was not read, and
    balance-rr came back balance-xor.

    Which headers a bond hashes on (``transmit-hash-policy``) the
    tree has no field for: the bond is noted in *hashed*, and the
    caller says it in a row
    (:func:`netcanon.migration._bonds.hash_not_read_row`).
    """
    for line in ticked(lines):
        if not line.startswith("add"):
            continue
        kv = _parse_kv(line)
        name = kv.get("name")
        if not name:
            continue
        slaves_raw = kv.get("slaves", "")
        members = [s.strip() for s in slaves_raw.split(",") if s.strip()]
        mode, balancing = _ROUTEROS_BONDING_MODE_TO_CANONICAL.get(
            kv.get("mode", "balance-rr").lower(), ("static", "hash")
        )
        lag = CanonicalLAG(
            name=name, members=members, mode=mode, balancing=balancing,
        )
        intent.lags.append(lag)
        if "transmit-hash-policy" in kv:
            hashed[name] = None

        # Also materialise the LAG as a CanonicalInterface so the
        # rest of the canonical model treats it uniformly (IP
        # addresses can be attached, etc.).
        iface = iface_by_name.setdefault(
            name,
            CanonicalInterface(
                name=name,
                interface_type="ianaift:ieee8023adLag",
            ),
        )
        if "comment" in kv:
            iface.description = kv["comment"]
        # Admin state, as the bridge and VLAN handlers read it: a
        # bond added ``disabled=yes`` is shut.
        if "disabled" in kv:
            iface.enabled = kv["disabled"].lower() == "no"
        # Reverse-link members.
        for m in members:
            m_iface = iface_by_name.setdefault(
                m,
                CanonicalInterface(
                    name=m,
                    interface_type=_infer_iface_type_from_name(m),
                ),
            )
            if m_iface.lag_member_of is None:
                m_iface.lag_member_of = name


#: RouterOS bonding ``mode`` -> (canonical mode, balancing)
#: (:mod:`netcanon.migration._bonds`).  A word not listed is read as
#: a static aggregate that hashes.
_ROUTEROS_BONDING_MODE_TO_CANONICAL = {
    "802.3ad": ("active", "hash"),
    "active-backup": ("active-backup", "hash"),
    "balance-rr": ("static", "round-robin"),
    "balance-xor": ("static", "hash"),
    "balance-tlb": ("active-backup", "transmit-load-balance"),
    "balance-alb": ("active-backup", "adaptive-load-balance"),
    "broadcast": ("static", "broadcast"),
}


def _parse_interface_tunnel(
    lines: list[str],
    iface_by_name: dict[str, CanonicalInterface],
    tunnel_kind: str,
    unread: dict[str, dict[str, set[str]]],
) -> None:
    """Parse ``/interface gre`` / ``/interface eoip`` / ``/interface ipip``
    sections into :class:`CanonicalInterface` records carrying the
    canonical ``tunnel_type`` discriminator and the tunnel's two ends.

    Expected shape (RouterOS)::

        /interface gre
        add name=gre-tun1 remote-address=1.2.3.4 local-address=5.6.7.8

    Populates ``iface.interface_type='ianaift:tunnel'`` plus
    ``iface.tunnel_type=<tunnel_kind>`` so the cross-vendor render
    path can pick the matching emit form, and the ends:
    ``local-address`` into ``tunnel_source_address`` and
    ``remote-address`` into ``tunnel_destination`` (MikroTik's GRE,
    EoIP and IPIP pages type both as an IP address).  The unspecified
    address (GRE's default ``local-address=0.0.0.0``, and the
    placeholder this codec writes for a tunnel with no destination)
    states no end.  Up to 0.8.2 neither end was read.

    Any other key of the line (EoIP's ``tunnel-id``, ``ipsec-secret``,
    ``keepalive`` and the rest), and an end that is not an address, is
    noted in *unread* by menu and tunnel, unless its value is empty or
    the default those pages give it (:data:`_TUNNEL_DEFAULTS`): a row
    names the keys and never their values (:func:`_tunnel_rows`).
    """
    menu = f"/interface {tunnel_kind}"
    for line in ticked(lines):
        if not line.startswith("add"):
            continue
        kv = _parse_kv(line)
        name = kv.get("name")
        if not name:
            continue
        not_read = {
            key for key, value in kv.items()
            if key not in _TUNNEL_KEYS_READ
            and value
            and _TUNNEL_DEFAULTS.get(key) != value
        }
        iface = iface_by_name.setdefault(
            name,
            CanonicalInterface(
                name=name,
                interface_type="ianaift:tunnel",
            ),
        )
        # Force the canonical type even if a prior section seeded the
        # iface with a different / empty type.
        iface.interface_type = "ianaift:tunnel"
        iface.tunnel_type = tunnel_kind
        for key, field in (
            ("local-address", "tunnel_source_address"),
            ("remote-address", "tunnel_destination"),
        ):
            end = _a_tunnel_end(kv.get(key, ""))
            if end is None:
                not_read.add(key)
            elif end:
                setattr(iface, field, end)
        if not_read:
            unread.setdefault(menu, {}).setdefault(name, set()).update(not_read)
        if "comment" in kv:
            iface.description = kv["comment"]
        if "disabled" in kv:
            iface.enabled = kv["disabled"].lower() == "no"
        if "mtu" in kv:
            # ``mtu=auto`` (the default) states no number.
            try:
                iface.mtu = int(kv["mtu"])
            except ValueError:
                pass


def _parse_interface_vrrp(
    lines: list[str],
    vrrp_scratch: dict[str, dict[str, Any]],
) -> None:
    """Parse the ``/interface vrrp`` section into scratch records.

    Each ``add`` line declares one VRRP pseudo-interface that lives at
    the top level of RouterOS' interface tree.  Sample::

        /interface vrrp
        add interface=ether1 name=vrrp10 vrid=10 priority=110 \\
            v3-protocol=ipv4 preemption-mode=yes interval=1s
        add interface=ether2 name=vrrp20 vrid=20 priority=90 \\
            preemption-mode=no authentication=simple password=foo

    Recognised attributes (mapped to canonical fields):

    * ``interface=X`` — parent interface that hosts the group; stored
      in the scratch dict under ``parent`` so the post-pass can attach
      the materialised CanonicalVRRPGroup to ``iface_by_name[X]``.
    * ``name=Y`` — pseudo-iface name; used as the scratch dict key and
      as the ``/ip address`` cross-reference target.
    * ``vrid=N`` — canonical ``group_id``.
    * ``priority=P`` — canonical ``priority``; defaults to 100.
    * ``preemption-mode=yes|no`` — canonical ``preempt``; defaults to
      ``True`` (the IETF VRRP default).
    * ``interval=Ns`` — canonical ``advertisement_interval``; the
      trailing ``s`` is RouterOS' time-unit suffix and stripped before
      parsing.  Defaults to 1.
    * ``v3-protocol=ipv4|ipv6`` — discriminator for which canonical
      virtual-IP list the ``/ip address`` post-pass populates.  Per
      RouterOS docs, defaults to ``ipv4`` when absent.
    * ``version=2|3`` — canonical ``vrrp_version``.  ``v3-protocol=ipv6``
      states version 3 as well: MikroTik's ``v3-protocol`` is "Valid
      only if the `version` is 3" (RouterOS manual, "interface vrrp").
      Neither: RouterOS 7's own, 3, in an export of RouterOS 7, else
      ``None`` (``VRRP_VERSION_NOT_STATED``).
    * ``authentication=ah|simple|none`` + ``password=X`` — combined
      into the canonical ``authentication`` field in
      ``<scheme>:<value>`` form (``ah:X``, ``plain:X``).  ``none`` /
      missing maps to the empty string.
    * ``disabled=yes`` — the router holds the instance and does not
      run it.  The canonical group has no such flag (a group is in
      force), so the instance is left out with the addresses on it,
      and a row says so (:func:`_vrrp_held_disabled`).  It stays in
      the scratch, marked, so that the address pass still routes its
      addresses here rather than onto an interface of its name.  Up
      to 0.8.2 the flag was not read, and a disabled instance came
      out running on every target.
    * ``on-master`` / ``on-backup`` / ``on-fail`` — scripts the router
      runs as the instance changes state.  The tree has no form for
      them; their keys are kept so that a row names them
      (:func:`_vrrp_script_rows`), never their text.  Up to 0.8.2
      they were dropped and nothing said so.
    """
    for line in ticked(lines):
        if not line.startswith("add"):
            continue
        kv = _parse_kv(line)
        parent = kv.get("interface", "")
        name = kv.get("name", "")
        if not parent or not name:
            continue
        try:
            vrid = int(kv.get("vrid", "1"))
        except ValueError:
            continue
        try:
            priority = int(kv.get("priority", "100"))
        except ValueError:
            priority = 100
        # ``interval`` accepts ``1``, ``1s``, ``500ms`` — we only model
        # whole-second intervals on the canonical surface, so round
        # millisecond values to the nearest second (min 1).
        interval_raw = (kv.get("interval", "1") or "1").strip()
        adv_interval = _parse_routeros_interval_seconds(interval_raw)
        preempt = kv.get("preemption-mode", "yes").lower() != "no"
        v3_protocol = kv.get("v3-protocol", "ipv4").lower()
        # The group's VRRP version: ``version=2|3``, or 3 where it
        # states ``v3-protocol=ipv6`` (valid in version 3 alone).  Up
        # to 0.8.2 it was not read, and the renderer's ``version=2``
        # did not come back.
        stated_version = kv.get("version", "").strip()
        if stated_version in ("2", "3"):
            vrrp_version: int | None = int(stated_version)
        else:
            vrrp_version = 3 if v3_protocol == "ipv6" else None
        auth = _build_routeros_auth(kv)
        vrrp_scratch[name] = {
            "disabled": kv.get("disabled", "").lower() in ("yes", "true"),
            "scripts": tuple(key for key in _VRRP_SCRIPTS if kv.get(key)),
            "parent": parent,
            "group_id": vrid,
            "priority": priority,
            "preempt": preempt,
            "advertisement_interval": adv_interval,
            "v3_protocol": v3_protocol,
            "vrrp_version": vrrp_version,
            "authentication": auth,
            "virtual_ips": [],
            "virtual_ipv6s": [],
            "virtual_ip_prefix": 0,    # populated by /ip address post-pass
            "virtual_ip6_prefix": 0,   # populated by /ipv6 address post-pass
        }


_TIME_INTERVAL_RE = re.compile(
    r"^(?P<value>\d+)(?P<unit>ms|s|m|h)?$",
    re.IGNORECASE,
)


def _parse_routeros_interval_seconds(raw: str) -> int:
    """Convert a RouterOS time literal into whole seconds (min 1).

    RouterOS interval values look like ``1``, ``1s``, ``500ms``, ``2m``;
    canonical advertisement_interval is an int seconds field, so this
    helper normalises.  Sub-second values round up to 1 (the smallest
    valid canonical value), unknown / unparseable input also falls back
    to 1.
    """
    m = _TIME_INTERVAL_RE.match(raw.strip())
    if not m:
        return 1
    value = int(m.group("value"))
    unit = (m.group("unit") or "s").lower()
    if unit == "ms":
        seconds = max(1, (value + 999) // 1000)
    elif unit == "s":
        seconds = max(1, value)
    elif unit == "m":
        seconds = max(1, value * 60)
    elif unit == "h":
        seconds = max(1, value * 3600)
    else:
        seconds = 1
    return seconds


def _build_routeros_auth(kv: dict[str, str]) -> str:
    """Combine RouterOS ``authentication=`` + ``password=`` into the
    canonical ``<scheme>:<value>`` token form.

    RouterOS auth modes (per the Manual:Interface/VRRP page):

    * ``none`` (or unset) — no authentication; canonical empty string.
    * ``simple`` — plaintext shared secret; canonical ``plain:<pwd>``.
    * ``ah`` — IPsec AH-style HMAC; canonical ``ah:<pwd>``.  RouterOS
      uses the same ``password=`` field for the AH key.

    Missing or empty passwords collapse to the empty string even when
    a non-none scheme is declared — operators routinely declare the
    scheme but defer the key to a secrets manager (the same pattern
    the local-users wire-up follows).
    """
    scheme = (kv.get("authentication") or "none").lower()
    password = kv.get("password", "")
    if scheme in ("none", ""):
        return ""
    if not password:
        return ""
    if scheme == "simple":
        return f"plain:{password}"
    if scheme == "ah":
        return f"ah:{password}"
    return ""


#: The keys of an ``/interface vrrp`` entry that hold a script the
#: router runs as the instance changes state (MikroTik, "VRRP").
_VRRP_SCRIPTS = ("on-backup", "on-fail", "on-master")


def _vrrp_held_disabled(
    vrrp_scratch: dict[str, dict[str, Any]],
) -> list[tuple[str, list[str]]]:
    """The VRRP instances the source holds disabled, as
    :func:`left_out_rows` takes them (``interface vrrp <name>``)."""
    return [
        ("disabled-vrrp", ["interface", "vrrp", name])
        for name, scratch in vrrp_scratch.items()
        if scratch["disabled"] and not scratch.get("removed")
    ]


#: The keys of a tunnel's ``add`` line :func:`_parse_interface_tunnel`
#: reads.
_TUNNEL_KEYS_READ = frozenset({
    "name", "comment", "disabled", "mtu", "local-address", "remote-address",
})
#: A key of a tunnel's ``add`` line at the default MikroTik's GRE, EoIP
#: and IPIP pages give it states nothing the tree lacks, and a verbose
#: export prints it: it is not named in a row.
_TUNNEL_DEFAULTS = {
    "allow-fast-path": "yes",
    "clamp-tcp-mss": "yes",
    "dont-fragment": "no",
    "keepalive": "10s,10",
    "l2mtu": "65535",
    "arp": "enabled",
    "arp-timeout": "auto",
}


def _a_tunnel_end(value: str) -> str | None:
    """*value* of ``local-address`` or ``remote-address`` as an end:
    the address, ``""`` where it states none (empty, or the unspecified
    address), and ``None`` where it is not an address."""
    if not value:
        return ""
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return None
    return "" if address.is_unspecified else str(address)


def _few(items: list[str], shown: int = 6) -> str:
    """*items* joined, the first *shown* of them and how many more."""
    head = ", ".join(items[:shown])
    rest = len(items) - shown
    return f"{head} and {rest} more" if rest > 0 else head


def _tunnel_rows(unread: dict[str, dict[str, set[str]]]) -> list[str]:
    """One row a tunnel menu whose ``add`` lines state what the parser
    does not read (:func:`_parse_interface_tunnel`), by the keys and
    never the values -- ``ipsec-secret`` is a secret: the tunnels are
    translated without them."""
    rows = []
    for menu, by_name in unread.items():
        keys = sorted({key for held in by_name.values() for key in held})
        rows.append(
            f"{menu}: {_few(keys)} of {len(by_name)} tunnel(s) "
            f"({_few(list(by_name))}) not read; not translated"
        )
    return rows


def _vrrp_script_rows(vrrp_scratch: dict[str, dict[str, Any]]) -> list[str]:
    """One row for the VRRP instances in force that hold a script, by
    the keys and never the text: the tree has no form for a script."""
    held = [s for s in vrrp_scratch.values() if s["scripts"] and not s["disabled"]]
    if not held:
        return []
    keys = sorted({key for s in held for key in s["scripts"]})
    return [
        f"/interface vrrp: {len(held)} instance(s) with a script run on a "
        f"change of state ({', '.join(keys)}); not translated, re-create "
        "them on the target"
    ]


def _materialise_vrrp_groups(
    vrrp_scratch: dict[str, dict[str, Any]],
    iface_by_name: dict[str, CanonicalInterface],
    *,
    not_stated: int | None = None,
) -> None:
    """Build :class:`CanonicalVRRPGroup` records from the scratch dict
    and attach them to their parent interfaces.

    A group that states no version is given *not_stated*: RouterOS 7's
    own (``VRRP_VERSION_NOT_STATED``) in an export whose header states
    RouterOS 7, and none in another, whose default no page read says.

    Parents are looked up by name; an unknown parent (the ``interface=``
    value didn't match anything we've parsed yet) results in a synthetic
    CanonicalInterface so the group still survives — RouterOS allows
    binding to any iface name and we'd rather carry a partial canonical
    record than drop the row.  Insertion order across the scratch dict
    is preserved so render output is deterministic.  An instance held
    disabled is left out (:func:`_vrrp_held_disabled` names it).
    """
    for scratch in vrrp_scratch.values():
        if scratch["disabled"]:
            continue
        parent_name = scratch["parent"]
        parent_iface = iface_by_name.get(parent_name)
        if parent_iface is None:
            parent_iface = CanonicalInterface(
                name=parent_name,
                interface_type=_infer_iface_type_from_name(parent_name),
            )
            iface_by_name[parent_name] = parent_iface
        group = CanonicalVRRPGroup(
            group_id=scratch["group_id"],
            mode="vrrp",
            virtual_ips=list(scratch["virtual_ips"]),
            virtual_ipv6s=list(scratch["virtual_ipv6s"]),
            priority=scratch["priority"],
            preempt=scratch["preempt"],
            advertisement_interval=scratch["advertisement_interval"],
            authentication=scratch["authentication"],
            vrrp_version=(
                scratch["vrrp_version"] if scratch["vrrp_version"] is not None
                else not_stated
            ),
            # (#22) Carry the VIP prefix stashed by the /ip[v6] address
            # post-pass onto the group so render preserves the on-wire netmask
            # instead of falling back to the parent interface's prefix.
            virtual_ip_prefix=scratch.get("virtual_ip_prefix", 0),
            virtual_ip6_prefix=scratch.get("virtual_ip6_prefix", 0),
        )
        parent_iface.vrrp_groups.append(group)


def _parse_ip_address(
    lines: list[str],
    iface_by_name: dict[str, CanonicalInterface],
    vrrp_scratch: dict[str, dict[str, Any]] | None = None,
    held_disabled: list[tuple[str, list[str]]] | None = None,
) -> None:
    """Parse ``add address=X/Y interface=Z`` lines and attach to iface.

    When ``Z`` matches a VRRP pseudo-interface name previously seen in
    ``/interface vrrp``, the address is routed into ``vrrp_scratch[Z]
    ['virtual_ips']`` (with the prefix tracked separately so the
    renderer can reconstruct ``X/Y``) rather than minting a phantom
    ``CanonicalInterface`` for the pseudo-name.

    Args:
        lines: The section's lines.
        iface_by_name: The interfaces so far, by name.
        vrrp_scratch: The VRRP instances (:func:`_parse_interface_vrrp`).
        held_disabled: Where an address of ``disabled=yes`` is put,
            as :func:`left_out_rows` takes it (``ip address <X/Y>``),
            and nowhere else: the router holds it and no interface
            answers on it.  Up to 0.8.2 the flag was not read, and
            such an address came out live on every target.
    """
    for line in ticked(lines):
        if not line.startswith("add"):
            continue
        kv = _parse_kv(line)
        addr = kv.get("address")
        iface_name = kv.get("interface")
        if not addr or not iface_name:
            continue
        if kv.get("disabled", "").lower() in ("yes", "true"):
            if held_disabled is not None:
                held_disabled.append(("disabled-address", ["ip", "address", addr]))
            continue
        if "/" in addr:
            ip_str, prefix_str = addr.split("/", 1)
            try:
                prefix_len = int(prefix_str)
            except ValueError as e:
                raise ParseError(
                    f"mikrotik_routeros: invalid CIDR prefix {prefix_str!r}",
                    path=f"/ip address/{iface_name}",
                    snippet=line[:120],
                ) from e
        else:
            # No CIDR prefix on the address.  Real-world RouterOS configs
            # (loopbacks, VRRP VIPs, rows authored/exported without the mask)
            # commonly write ``address=X ... network=X`` — a host whose network
            # base equals the host itself, which is only consistent with a /32.
            # Infer /32 rather than aborting the entire config: it's the
            # faithful reading of ``address==network`` and the safe, non-
            # over-claiming default when the mask is simply absent.  Observed
            # across the dogfood corpus on lo/loopback0/vrrpN host rows.
            ip_str = addr
            prefix_len = 32
        # Route VIP rows to the VRRP scratch — don't materialise a
        # phantom CanonicalInterface for ``vrrpN`` pseudo-names.
        if vrrp_scratch is not None and iface_name in vrrp_scratch:
            scratch = vrrp_scratch[iface_name]
            scratch["virtual_ips"].append(ip_str.strip())
            # Stash the prefix length so the renderer can rebuild
            # ``/ip address add address=X/Y`` cleanly.  First non-zero
            # value wins; subsequent VIPs on the same group reuse it.
            if not scratch.get("virtual_ip_prefix"):
                scratch["virtual_ip_prefix"] = prefix_len
            continue
        iface = iface_by_name.setdefault(
            iface_name,
            CanonicalInterface(
                name=iface_name,
                interface_type=_infer_iface_type_from_name(iface_name),
            ),
        )
        iface.ipv4_addresses.append(CanonicalIPv4Address(
            ip=ip_str.strip(),
            prefix_length=prefix_len,
        ))


def _parse_ipv6_address(
    lines: list[str],
    iface_by_name: dict[str, CanonicalInterface],
    vrrp_scratch: dict[str, dict[str, Any]] | None = None,
    held_disabled: list[tuple[str, list[str]]] | None = None,
    made: MadeAddresses | None = None,
) -> None:
    """Parse ``/ipv6 address`` section entries (GAP-EVPN-3).

    Mirrors :func:`_parse_ip_address` for v6.  RouterOS form:
        /ipv6 address
        add address=2001:db8::1/64 interface=ether1
        add address=fe80::1/64 interface=ether1 advertise=no

    When ``interface`` references a known VRRP pseudo-name (the
    ``v3-protocol=ipv6`` flavour of an ``/interface vrrp`` group) the
    v6 address is routed into the scratch record's ``virtual_ipv6s``
    list rather than minting a phantom CanonicalInterface.  An address
    of ``disabled=yes`` goes to *held_disabled* (``ipv6 address
    <X/Y>``) and nowhere else, as in :func:`_parse_ip_address`.  One
    of ``eui-64=yes`` goes to *made*, whatever its last 64 bits are: the
    router makes them ("Whether to calculate EUI-64 address and use it as
    last 64 bits of the IPv6 address", MikroTik, IP Addressing, read as a
    search excerpt).  So does one of ``from-pool=<name>``: its prefix is
    the pool's, and ``address=`` is the last part of it, with a length or
    with none.
    """
    for line in ticked(lines):
        if not line.startswith("add"):
            continue
        kv = _parse_kv(line)
        addr = kv.get("address")
        iface_name = kv.get("interface")
        from_a_pool = bool(kv.get("from-pool"))
        if not iface_name or not (addr or from_a_pool):
            continue
        if kv.get("disabled", "").lower() in ("yes", "true"):
            if held_disabled is not None:
                held_disabled.append(("disabled-address", ["ipv6", "address", addr or "from a pool"]))
            continue
        if made is not None and (from_a_pool or kv.get("eui-64", "").lower() in ("yes", "true")):
            if from_a_pool:
                made.pooled(iface_name, addr)
            else:
                made.made(iface_name, addr or "", "eui-64=yes")
            if vrrp_scratch is None or iface_name not in vrrp_scratch:
                # The port is there, with no address.
                iface_by_name.setdefault(iface_name, CanonicalInterface(
                    name=iface_name,
                    interface_type=_infer_iface_type_from_name(iface_name),
                ))
            continue
        if not addr or "/" not in addr:
            continue
        ip_str, prefix_str = addr.split("/", 1)
        try:
            prefix_len = int(prefix_str)
        except ValueError:
            continue
        # Route v6 VIPs into the VRRP scratch when the interface name
        # matches a known pseudo-iface (v3-protocol=ipv6 group).  The
        # prefix is stashed under ``virtual_ip6_prefix`` so the
        # renderer can rebuild the ``/ipv6 address`` line.
        if vrrp_scratch is not None and iface_name in vrrp_scratch:
            scratch = vrrp_scratch[iface_name]
            scratch["virtual_ipv6s"].append(ip_str.strip())
            if not scratch.get("virtual_ip6_prefix"):
                scratch["virtual_ip6_prefix"] = prefix_len
            continue
        # Scope inferred from fe80::/10 — RouterOS doesn't keyword-tag
        # link-local addresses on the wire (the ``advertise=no`` flag
        # is informational; we don't model it).
        lo = ip_str.strip().lower()
        scope = (
            "link-local"
            if (
                len(lo) >= 3
                and lo[:2] == "fe"
                and lo[2] in ("8", "9", "a", "b")
            )
            else "global"
        )
        iface = iface_by_name.setdefault(
            iface_name,
            CanonicalInterface(
                name=iface_name,
                interface_type=_infer_iface_type_from_name(iface_name),
            ),
        )
        iface.ipv6_addresses.append(CanonicalIPv6Address(
            ip=ip_str.strip(),
            prefix_length=prefix_len,
            scope=scope,
        ))


class _TrapHosts:
    """The trap hosts of ``/snmp``, gathered over every section that
    states them and read after the last (:meth:`read`).

    ``trap-target`` lists the trap hosts, and ``trap-community`` names
    the community record every one of them is sent its traps with
    (MikroTik, SNMP): each host is given it.  The router has one of
    each setting, and a config may state them in ``/snmp`` sections of
    their own -- this codec's renderer writes ``trap-community`` in a
    section after the communities are made -- so neither is resolved
    until every section has been read.

    Under ``trap-version=3`` the hosts are sent an "SNMPv3 trap, using
    the authentication and encryption of the ``trap-community``", whose
    name "works as ... the security name for SNMPv3" (MikroTik, RouterOS
    manual, ``/snmp`` and ``/snmp/community``): every host is sent
    SNMPv3 notifications as that record, at its ``security``.  Where the
    record is an SNMPv3 user of the config (``security=authorized`` or
    ``private``, :func:`_v3_user`), each host is read as sent as that
    user at its level; otherwise -- a record of ``security=none``, or
    none of that name -- the hosts are not read, and a row counts them
    (never naming the record).  ``trap-community`` is ``public`` where
    no line states it, the router's default.  Up to 0.8.2 every host
    under ``trap-version=3`` was the row; read as v2c hosts before
    that, they were sent the tree's first community on every target, a
    string the receiver was never given.
    """

    def __init__(self) -> None:
        self.targets: list[str] = []
        self.community = ""
        self.version_3 = False

    def read(self, intent: CanonicalIntent) -> None:
        """Put the hosts on *intent*, or the row that counts them."""
        if not self.targets or intent.snmp is None:
            return
        if self.version_3:
            name = self.community or "public"
            user = next(
                (u for u in ticked(intent.snmp.v3_users) if u.name == name), None,
            )
            if user is None:
                intent.dropped_tier3_sections.append(
                    f"/snmp trap-version=3: {len(self.targets)} trap host(s) "
                    "sent SNMPv3 notifications as the record trap-community "
                    "names, which is no SNMPv3 user of this config (security "
                    "authorized or private); not translated"
                )
                return
            level = "priv" if user.priv_protocol else "auth"
            for address in ticked(self.targets):
                intent.snmp.trap_hosts.append(CanonicalSNMPTrapHost(
                    address=address, v3_user=user.name, security_level=level,
                ))
            return
        for address in ticked(self.targets):
            intent.snmp.trap_hosts.append(
                CanonicalSNMPTrapHost(address=address, community=self.community),
            )


class _SnmpService:
    """What the ``/snmp set`` lines say of the SNMP service: whether it
    runs, and in which VRF it listens.

    ``enabled`` is ``no`` by default and ``vrf`` is ``main`` (MikroTik,
    RouterOS manual, ``/snmp``).  An export leaves out a setting at its
    default, so a text that states no ``enabled`` is one of a router that
    answers no one.  The last line that states a setting holds, whichever
    ``/snmp`` section it is in.  One that may limit it in a form that is
    not read counts as switching the service off, until a later line
    states that setting.
    """

    #: What a ``/snmp`` line can state (MikroTik, "SNMP").
    _KEYS = frozenset({
        "contact", "enabled", "engine-id", "engine-id-suffix", "location",
        "src-address", "trap-community", "trap-generators", "trap-interfaces",
        "trap-target", "trap-version", "vrf",
    })
    _OPEN_AT: ClassVar[dict[str, str]] = {"enabled": "yes", "vrf": "main"}

    def __init__(self) -> None:
        self.stated = ""
        self.vrf = "main"
        self._in_doubt: set[str] = set()

    def read(self, line: str) -> dict[str, str]:
        """Take what *line* says of the service; give what it states."""
        kv, limited = stated(line, _parse_kv, self._KEYS, self._OPEN_AT)
        self.stated = kv.get("enabled", self.stated).strip().lower()
        self.vrf = kv.get("vrf", self.vrf).strip()
        self._in_doubt = (self._in_doubt | limited) - kv.keys()
        return kv

    @property
    def may_be_off(self) -> bool:
        """The text states that SNMP is on, and a later line may limit it."""
        return self.stated in ("yes", "true") and bool(self._in_doubt)

    @property
    def enabled(self) -> bool:
        return self.stated in ("yes", "true") and not self._in_doubt


def _what_snmp_does_not_answer(
    intent: CanonicalIntent, service: _SnmpService, users_limited: set[str],
) -> list[str]:
    """Take out of the tree's SNMP, in place, what the router answers to
    fewer than an output would, and give the rows: the users *users_limited*
    names, then everything of a service that is off or listens in another
    VRF (:class:`_SnmpService`).  Asked once the trap hosts are read, so
    that a host sent as such a user goes with it."""
    snmp = intent.snmp
    rows = users_left_out(
        snmp, users_limited, "/snmp community",
        "answered only to the hosts of a list (addresses=) or given no read "
        "access (read-access=no), which the tree has no form for",
    )
    if service.may_be_off:
        rows += agent_off(
            snmp,
            "SNMP counts as switched off, because a later line under `/snmp` "
            "is in a form that is not read and may switch it off or to "
            "another VRF",
            "if it is on, add `/snmp set enabled=yes vrf=main` to the end of "
            "the text and translate it again",
            since="",
        )
    elif not service.enabled and service.stated:
        rows += agent_off(
            snmp, "SNMP is switched off on the source (`enabled=no` under `/snmp`)",
        )
    elif not service.enabled:
        rows += agent_off(
            snmp,
            "SNMP counts as switched off, because the text has no "
            "`enabled=yes` under `/snmp` (if it is on, add `/snmp set "
            "enabled=yes` to the text and translate it again)",
            "an export leaves out a setting at its default, which is off, "
            "and a part of a config may lack the line",
        )
    elif service.vrf != "main":
        rows += agent_in_another_vrf(snmp, "/snmp set vrf")
    if rows and says_nothing(snmp):
        intent.snmp = None
    return rows


def _parse_snmp_root(
    lines: list[str], intent: CanonicalIntent, trap_hosts: _TrapHosts,
    service: _SnmpService,
) -> None:
    """Parse ``/snmp set enabled=yes contact=X location=Y`` (Tier 2).

    Sets global SNMP agent properties (contact + location).  The
    community strings live under ``/snmp community`` and are handled
    by :func:`_parse_snmp_community`; what the lines say of the trap
    hosts is stated to *trap_hosts*, and what they say of the service to
    *service*, which the caller reads after the last section.
    """
    for line in ticked(lines):
        kv = service.read(line)
        if not kv:
            continue
        if intent.snmp is None:
            intent.snmp = CanonicalSNMP()
        if "contact" in kv:
            intent.snmp.contact = kv["contact"]
        if "location" in kv:
            intent.snmp.location = kv["location"]
        if "trap-target" in kv:
            for host in ticked(kv["trap-target"].split(",")):
                if host.strip():
                    trap_hosts.targets.append(host.strip())
        if "trap-community" in kv:
            trap_hosts.community = kv["trap-community"]
        if "trap-version" in kv:
            trap_hosts.version_3 = kv["trap-version"].strip() == "3"


def _parse_radius(
    lines: list[str], intent: CanonicalIntent,
) -> int:
    """Parse ``/radius`` section entries into CanonicalRADIUSServer.

    RouterOS form:
        /radius
        add address=10.0.0.4 secret=shared-secret service=login,dhcp \\
            authentication-port=1812 accounting-port=1813

    An entry of ``disabled=yes`` (``no`` by default: MikroTik, RADIUS) is
    held by the router and asked nothing, so it is not read.  Up to 0.8.2
    it was written as a server in use.

    Returns:
        How many entries of *lines* are disabled.
    """
    disabled = 0
    for line in ticked(lines):
        if not line.startswith("add"):
            continue
        kv = _parse_kv(line)
        address = kv.get("address")
        if not address:
            continue
        if kv.get("disabled", "").strip().lower() in ("yes", "true"):
            disabled += 1
            continue
        auth_port = 1812
        acct_port = 1813
        try:
            auth_port = int(kv.get("authentication-port") or 1812)
        except ValueError:
            pass
        try:
            acct_port = int(kv.get("accounting-port") or 1813)
        except ValueError:
            pass
        intent.radius_servers.append(CanonicalRADIUSServer(
            host=address,
            key=kv.get("secret", ""),
            auth_port=auth_port,
            acct_port=acct_port,
        ))
    return disabled


#: RouterOS's lease time for a server that states none: "lease-time
#: ... Default: 30m" (MikroTik, RouterOS manual, ``/ip dhcp-server``).
DEFAULT_LEASE = 1800

#: A RouterOS time in units, as an export writes one (``30m``, ``3d``,
#: ``1d12h``), and as a clock after any weeks and days, as RouterOS
#: prints one (``3d00:00:00``).
_TIME_IN_UNITS = re.compile(
    r"(?:(\d{1,7})w)?(?:(\d{1,7})d)?(?:(\d{1,7})h)?(?:(\d{1,7})m)?(?:(\d{1,7})s)?",
)
_TIME_AS_A_CLOCK = re.compile(r"(?:(\d{1,7})w)?(?:(\d{1,7})d)?(\d{1,7}):(\d\d):(\d\d)")


def seconds_of(text: str) -> int | None:
    """The seconds of a RouterOS time, or ``None`` for a form this
    parser does not read."""
    found = (_TIME_IN_UNITS.fullmatch(text) if text else None) or _TIME_AS_A_CLOCK.fullmatch(text)
    if found is None:
        return None
    weeks, days, hours, minutes, seconds = (int(part or 0) for part in found.groups())
    return (((weeks * 7 + days) * 24 + hours) * 60 + minutes) * 60 + seconds


def _dhcp_networks(lines: list[str]) -> tuple[list[CanonicalDHCPPool], list[dict[str, str]]]:
    """Each ``/ip dhcp-server network`` entry, in the order of the
    config, as a pool of its options: its network, gateway, DNS servers
    and domain.  The ``address`` of an entry is "the network DHCP
    server(s) will lease addresses from" (the RouterOS manual), and a
    server gives an address the options of the entry that holds it.

    Returns:
        The pools, and beside each (at the same position) every key of
        its line, for :class:`_SettingsNotPlaced` to say what the tree
        has no place for.
    """
    networks: list[CanonicalDHCPPool] = []
    settings: list[dict[str, str]] = []
    for line in ticked(lines):
        if not line.startswith("add"):
            continue
        kv = _parse_kv(line)
        address = kv.get("address")
        if not address:
            continue
        pool = CanonicalDHCPPool(
            network=address,
            gateway=kv.get("gateway", ""),
            domain_name=kv.get("domain", ""),
        )
        dns_raw = kv.get("dns-server", "")
        if dns_raw:
            pool.dns_servers.extend(
                s.strip() for s in dns_raw.split(",") if s.strip()
            )
        networks.append(pool)
        settings.append(kv)
    return networks, settings


def _runs_of(ranges: str) -> tuple[list[tuple[int, int]], bool]:
    """The runs of a ``ranges=`` value -- "IP address list of
    non-overlapping IP address ranges in the form of:
    ``from1-to1,from2-to2,...,fromN-toN``" (the RouterOS manual) -- as
    integers, in address order, ranges that meet or overlap made one
    run; and whether a piece of it is in a form this parser does not
    read (an address alone, a prefix)."""
    runs: list[tuple[int, int]] = []
    unread = False
    for piece in ticked(ranges.split(",")):
        start, dash, end = piece.strip().partition("-")
        low = as_int(start.strip()) if dash else None
        high = as_int(end.strip()) if dash else None
        if low is None or high is None or low > high:
            unread = unread or bool(piece.strip())
            continue
        runs.append((low, high))
    merged: list[tuple[int, int]] = []
    for low, high in ticked(sorted(runs)):
        if merged and low <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(high, merged[-1][1]))
        else:
            merged.append((low, high))
    return merged, unread


class _IPPool:
    """One ``/ip pool``: its runs, whether a piece of its ``ranges=``
    is in a form this parser does not read, and its ``next-pool=``."""

    __slots__ = ("next_pool", "runs", "unread")

    def __init__(self, kv: dict[str, str]) -> None:
        self.runs, self.unread = _runs_of(kv.get("ranges", ""))
        self.next_pool = kv.get("next-pool", "")


def _ip_pools(lines: list[str]) -> dict[str, _IPPool]:
    """Each ``/ip pool`` by its ``name=``; of two of one name the first
    is kept."""
    pools: dict[str, _IPPool] = {}
    for line in ticked(lines):
        if line.startswith("add"):
            kv = _parse_kv(line)
            pools.setdefault(kv.get("name", ""), _IPPool(kv))
    return pools


class _NetworkIndex:
    """The ``/ip dhcp-server network`` entries by what they hold: by
    prefix length, a network's address to the first entry, in the order
    of the config, that states it.  An address asks once for each
    prefix length there is, not once for each entry."""

    def __init__(self, networks: list[CanonicalDHCPPool]) -> None:
        self._served: dict[int, dict[int, int]] = {}
        for position, pool in enumerate(ticked(networks)):
            try:
                network = ipaddress.IPv4Network(pool.network, strict=False)
            except (ValueError, ipaddress.AddressValueError):
                continue
            self._served.setdefault(network.prefixlen, {}).setdefault(
                int(network.network_address), position,
            )

    def first_holding(self, address: int) -> int | None:
        """The first entry, in the order of the config, whose network
        holds *address*."""
        found: int | None = None
        for prefixlen, by_address in self._served.items():
            hit = by_address.get(address >> (32 - prefixlen) << (32 - prefixlen))
            if hit is not None and (found is None or hit < found):
                found = hit
        return found


#: Why a ``/ip dhcp-server`` in force is not translated, by its own
#: words: each a row that names a few servers.
_SERVER_NOT_TRANSLATED = {
    "static-only": (
        "address-pool=static-only -- the server leases only the addresses "
        "of its static leases, which the tree does not hold; not translated"
    ),
    "relayed": (
        "relay= a server of the requests a relay sends, for a network that "
        "is not its interface's; not translated"
    ),
    "vrf": (
        "interface= an interface in a VRF, and no VRF of a RouterOS config is "
        "read; not translated"
    ),
    "no pool": "address-pool= names no /ip pool of the config; not translated",
    "no range": (
        "address-pool= names an /ip pool that states no range this parser "
        "reads; not translated"
    ),
}

#: The most characters of a name a DHCP row shows.
_SHOWN = 40


def _shown(name: str) -> str:
    """*name* as a DHCP row shows it: its first characters, on one
    line."""
    name = " ".join(name.split()) or "with no name"
    return name if len(name) <= _SHOWN else name[: _SHOWN - 1] + "…"


#: The keys of an ``/ip dhcp-server`` line that the parser reads, or
#: that set nothing the server does (its name, its comment).
_SERVER_READ = frozenset({
    "name", "comment", "interface", "address-pool", "lease-time", "disabled", "relay",
})

#: The default of each other key of an ``/ip dhcp-server`` line, as
#: MikroTik's manual gives it (RouterOS manual, "DHCP", the properties
#: of ``/ip dhcp-server``).  An export with ``verbose`` prints every
#: key, its default included: a key at its default states nothing.
_SERVER_DEFAULTS = {
    "add-arp": "no",
    "allow-dual-stack-queue": "yes",
    "always-broadcast": "no",
    "authoritative": "yes",
    "bootp-lease-time": "forever",
    "bootp-support": "static",
    "client-mac-limit": "unlimited",
    "conflict-detection": "yes",
    "delay-threshold": "none",
    "dhcp-option-set": "none",
    "dynamic-lease-identifiers": "client-id,client-mac",
    "insert-queue-before": "first",
    "lease-script": "",
    "parent-queue": "none",
    "server-address": "0.0.0.0",
    "support-broadband-tr101": "no",
    "use-framed-as-classless": "yes",
    "use-radius": "no",
    "use-reconfigure": "no",
}

#: The keys of an ``/ip dhcp-server network`` line that the parser
#: reads, or that set nothing a client is given (its comment).
_NETWORK_READ = frozenset({"address", "comment", "gateway", "dns-server", "domain"})

#: The default of each other key of an ``/ip dhcp-server network``
#: line, from the same page.  A ``netmask`` of the length of the
#: entry's own prefix states nothing either: "If set to '0' - netmask
#: from network address will be used".
_NETWORK_DEFAULTS = {
    "boot-file-name": "",
    "caps-manager": "",
    "dhcp-option": "",
    "dhcp-option-set": "",
    "dns-none": "no",
    "netmask": "0",
    "next-server": "",
    "ntp-none": "no",
    "ntp-server": "",
    "wins-server": "",
}

#: The most keys of one kind of line, and the most sections under
#: ``/ip dhcp-server``, that are each given a row; the rest are counted
#: in one.
_SETTINGS_LISTED = 30

#: The sections under ``/ip dhcp-server`` that are not said.
#: ``config`` is how the router keeps its leases (on disk, and how
#: often) and its RADIUS accounting: MikroTik's manual gives no
#: default for any of its settings, and an export with ``verbose``
#: prints the section in every config, so a row for it would be in
#: every such job and say nothing.  It is among the known limitations.
_SECTIONS_NOT_SAID = frozenset({"/ip dhcp-server config"})


class _SettingsNotPlaced:
    """The keys of one kind of DHCP line (a server, a network entry)
    that the tree has no place for, by key, each with the lines that
    state it; said in rows that show the key and never its value.

    A key the parser reads is not said, nor one whose value is blank
    (nothing set) or the manual's default (see :data:`_SERVER_DEFAULTS`).
    The defaults are RouterOS 7's: in an export of another release a
    key at RouterOS 7's default is read as stating nothing, and one row
    says which keys were, since that release's own default is not
    established.
    """

    def __init__(self, path: str, read: frozenset[str], defaults: dict[str, str], *, seven: bool) -> None:
        self._path = path
        self._read = read
        self._defaults = defaults
        self._seven = seven
        self._keys: dict[str, dict[str, None]] = {}
        self._at_seven: dict[str, None] = {}
        self._at_seven_lines: dict[str, None] = {}

    def note(self, kv: dict[str, str], label: str) -> None:
        """Note each key of the line *kv*, shown as *label*, that the
        tree has no place for."""
        for key, value in kv.items():
            if key in self._read or not value:
                continue
            if self._defaults.get(key) == value:
                if not self._seven:
                    self._at_seven[key] = None
                    self._at_seven_lines[label] = None
                continue
            self._keys.setdefault(key, {})[label] = None

    def rows(self) -> list[str]:
        """A row for each key noted, up to :data:`_SETTINGS_LISTED` of
        them and one that counts the rest; and the row of the keys at
        RouterOS 7's default in an export of another release."""
        rows = [
            f"{self._path} {a_few_named(list(labels))}: {_shown(key)}= a setting "
            "the tree has no place for; not translated"
            for key, labels in islice(self._keys.items(), _SETTINGS_LISTED)
        ]
        if len(self._keys) > _SETTINGS_LISTED:
            rows.append(
                f"({len(self._keys) - _SETTINGS_LISTED} more settings of {self._path} "
                "the tree has no place for; not translated, not listed)",
            )
        if self._at_seven:
            keys = [f"{_shown(key)}=" for key in self._at_seven]
            rows.append(
                f"{self._path} {a_few_named(list(self._at_seven_lines))}: {a_few_named(keys)} "
                "at RouterOS 7's default, read as stating nothing; the default of "
                "the source's release is not established, and none is translated",
            )
        return rows


def _a_netmask_of_its_own_prefix(kv: dict[str, str]) -> dict[str, str]:
    """*kv* without its ``netmask``, where the netmask is the length of
    the entry's own prefix (which ``netmask=0`` gives as well)."""
    try:
        prefix = ipaddress.IPv4Network(kv.get("address", ""), strict=False).prefixlen
    except (ValueError, ipaddress.AddressValueError):
        return kv
    if kv.get("netmask") != str(prefix):
        return kv
    return {key: value for key, value in kv.items() if key != "netmask"}


def _not_translated(kv: dict[str, str], pools: dict[str, _IPPool]) -> str:
    """Why the server of *kv* is not translated (a key of
    :data:`_SERVER_NOT_TRANSLATED`), or ``""``.  The manual's defaults:
    ``address-pool`` "static-only", ``relay`` "0.0.0.0 (default) - Only
    requests from directly connected clients"."""
    if kv.get("relay", "0.0.0.0") != "0.0.0.0":
        return "relayed"
    pool = kv.get("address-pool", "static-only")
    if pool == "static-only":
        return "static-only"
    return "" if pool in pools else "no pool"


class _DHCPServers:
    """The tree's DHCP pools of a RouterOS config, read once the whole
    config has been: a server names its ``/ip pool``, and its options
    are those of the ``/ip dhcp-server network`` entry that holds its
    addresses, wherever in the config either is.

    RouterOS spreads a DHCP server over three sections:
    ``/ip dhcp-server`` (the server: the interface it runs on, the pool
    it takes addresses from, its lease time), ``/ip pool`` (the ranges)
    and ``/ip dhcp-server network`` (the options given with an address
    of that network).  So a pool of the tree is a server in force that
    takes its addresses from a pool, and nothing else is: a network
    entry or an ``/ip pool`` that no such server takes serves nothing
    (a pool can be PPP's, a hotspot's or IPsec's), and each is said in a
    row, as is each server that is not translated and why.  A server
    whose ``disabled=yes`` is left out and said.  Of a ``ranges=`` of
    several runs the largest is the pool's range, the lower of two as
    large (as the FortiOS parser reads a server's), and the others are
    held beside it (``more_ranges``), in address order.

    What a translated server or the network entry it uses states that
    the tree has no place for (an NTP or WINS server, ``next-server``,
    ``boot-file-name``, ``dhcp-option``, ``use-radius``,
    ``lease-script``, ``add-arp`` and the like) is said, a row a key
    (:class:`_SettingsNotPlaced`), and so is each section under
    ``/ip dhcp-server`` that holds an entry -- static leases (``lease``),
    ``option``, ``option sets`` and any other -- but ``config``
    (:data:`_SECTIONS_NOT_SAID`).  A row shows a key or a section, never
    a value.
    """

    def __init__(self, version: str) -> None:
        self.servers: list[str] = []
        self.networks: list[str] = []
        self.pools: list[str] = []
        #: Each section under ``/ip dhcp-server`` but ``network``, by
        #: its header, with its lines.
        self.other: dict[str, list[str]] = {}
        self._version = version
        self._why: dict[str, list[str]] = {reason: [] for reason in _SERVER_NOT_TRANSLATED}
        self._no_lease: list[str] = []
        self._unread_lease: list[str] = []
        self._no_network: list[str] = []
        seven = version.startswith("7.")
        self._server_settings = _SettingsNotPlaced(
            "/ip dhcp-server", _SERVER_READ, _SERVER_DEFAULTS, seven=seven,
        )
        self._network_settings = _SettingsNotPlaced(
            "/ip dhcp-server network", _NETWORK_READ, _NETWORK_DEFAULTS, seven=seven,
        )

    def _lease_of(self, kv: dict[str, str], label: str) -> int:
        """The lease time of the server of *kv*: RouterOS's default
        where it states none (said, unless the release is RouterOS 7,
        whose manual gives the default) or one this parser does not
        read (said)."""
        text = kv.get("lease-time")
        if text is None:
            if not self._version.startswith("7."):
                self._no_lease.append(label)
            return DEFAULT_LEASE
        seconds = seconds_of(text)
        if seconds is None:
            self._unread_lease.append(label)
            return DEFAULT_LEASE
        return seconds

    def read(
        self, vrfs: _VRFMembers,
    ) -> tuple[list[CanonicalDHCPPool], list[str], list[tuple[str, list[str]]]]:
        """The pools, but for those on an interface in a VRF (*vrfs*),
        the rows of ``dropped_tier3_sections`` (each a
        reason, naming a few), and the servers left out because they
        are not in force, for
        :func:`netcanon.migration._tier3_detection.left_out_rows`."""
        options, settings = _dhcp_networks(self.networks)
        index = _NetworkIndex(options)
        pools = _ip_pools(self.pools)
        found: list[CanonicalDHCPPool] = []
        left_out: list[tuple[str, list[str]]] = []
        taken: dict[str, None] = {}
        used: set[int] = set()
        for line in ticked(self.servers):
            if not line.startswith("add"):
                continue
            kv = _parse_kv(line)
            label = _shown(kv.get("name", ""))
            if kv.get("disabled") in ("yes", "true"):
                left_out.append(("disabled", ["ip", "dhcp-server", label]))
                continue
            reason = (
                "vrf" if vrfs.holds(kv.get("interface", "")) else _not_translated(kv, pools)
            )
            if reason:
                self._why[reason].append(label)
                continue
            taken[kv["address-pool"]] = None
            runs = pools[kv["address-pool"]].runs
            if not runs:
                self._why["no range"].append(label)
                continue
            low, high = max(runs, key=lambda run: (run[1] - run[0], -run[0]))
            position = index.first_holding(low)
            if position is None:
                pool = CanonicalDHCPPool()
                self._no_network.append(label)
            else:
                pool = options[position].model_copy(deep=True)
                used.add(position)
            pool.interface = kv.get("interface", "")
            pool.start_ip, pool.end_ip = as_text(low), as_text(high)
            pool.more_ranges = [
                CanonicalDHCPRange(start_ip=as_text(run_low), end_ip=as_text(run_high))
                for run_low, run_high in ticked(runs) if (run_low, run_high) != (low, high)
            ]
            pool.lease_time = self._lease_of(kv, label)
            found.append(pool)
            self._server_settings.note(kv, label)
        rows = self._rows(pools, taken)
        idle: list[str] = []
        for position, pool in enumerate(ticked(options)):
            if position in used:
                self._network_settings.note(
                    _a_netmask_of_its_own_prefix(settings[position]), _shown(pool.network),
                )
            else:
                idle.append(_shown(pool.network))
        if idle:
            rows.append(
                f"/ip dhcp-server network {a_few_named(idle)}: no DHCP server "
                "translated here hands out an address of it; not translated",
            )
        rows += self._server_settings.rows()
        rows += self._network_settings.rows()
        rows += self._other_rows()
        return found, rows, left_out

    def _other_rows(self) -> list[str]:
        """A row for each section under ``/ip dhcp-server`` that holds
        a line and is said, up to :data:`_SETTINGS_LISTED` of them and
        one that counts the rest: what it holds is not translated."""
        sections = [
            section for section, lines in ticked(self.other.items())
            if lines and section not in _SECTIONS_NOT_SAID
        ]
        rows: list[str] = []
        for section in sections[:_SETTINGS_LISTED]:
            count = len(self.other[section])
            if section == "/ip dhcp-server lease":
                rows.append(
                    f"/ip dhcp-server lease: {count} static lease{'' if count == 1 else 's'} "
                    "(an address kept for one client), which the tree does not hold; "
                    "not translated",
                )
            else:
                rows.append(
                    f"{_shown(section)}: {count} entr{'y' if count == 1 else 'ies'} "
                    "the tree has no place for; not translated",
                )
        if len(sections) > _SETTINGS_LISTED:
            rows.append(
                f"({len(sections) - _SETTINGS_LISTED} more sections under /ip dhcp-server "
                "not translated; not listed)",
            )
        return rows

    def _rows(self, pools: dict[str, _IPPool], taken: dict[str, None]) -> list[str]:
        """The rows of the servers and the pools."""
        rows = [
            f"/ip dhcp-server {a_few_named(labels)}: {_SERVER_NOT_TRANSLATED[reason]}"
            for reason, labels in self._why.items() if labels
        ]
        said = (
            (self._no_lease, "no lease-time, which is read as 30m, RouterOS 7's "
             "default; the default of the source's release is not established"),
            (self._unread_lease, "lease-time= a time in a form this parser does "
             "not read; read as 30m, RouterOS's default"),
            (self._no_network, "no /ip dhcp-server network holds its addresses; "
             "its pool is translated with no network and no options"),
        )
        rows += [f"/ip dhcp-server {a_few_named(labels)}: {why}" for labels, why in said if labels]
        unread = [_shown(name) for name in taken if pools[name].unread]
        if unread:
            rows.append(
                f"/ip pool {a_few_named(unread)}: ranges= a range in a form "
                "this parser does not read (it reads <from>-<to>); not translated",
            )
        chained = [_shown(name) for name in taken if pools[name].next_pool]
        if chained:
            rows.append(
                f"/ip pool {a_few_named(chained)}: next-pool= the pool its "
                "server takes addresses from once this one's are taken; not "
                "translated",
            )
        idle = [_shown(name) for name in pools if name not in taken]
        if idle:
            rows.append(
                f"/ip pool {a_few_named(idle)}: no DHCP server translated here "
                "takes addresses from it (a pool can be PPP's, a hotspot's or "
                "IPsec's); not translated",
            )
        return rows


#: The keys of an ``/ip dhcp-client`` line that are read, or that say
#: nothing of the address (``comment``; ``name``, the client's own name,
#: which RouterOS makes up where none is given).
_CLIENT_READ = frozenset({"interface", "comment", "disabled", "name"})

#: The default of each other key of an ``/ip dhcp-client`` line, as
#: MikroTik's CLI reference gives it for RouterOS 7 (``ip
#: dhcp-client``); that of ``dhcp-options`` is what a verbose export
#: prints for a client nobody set it on (inferred).
_CLIENT_DEFAULTS = {
    "add-default-route": "yes",
    "allow-reconfigure": "no",
    "check-gateway": "none",
    "default-route-distance": "1",
    "default-route-tables": "default",
    "dhcp-options": "hostname,clientid",
    "use-peer-dns": "yes",
    "use-peer-ntp": "yes",
}

#: The releases whose client is off unless its line says otherwise.
_CLIENT_OFF_UNLESS_STATED = frozenset({"2", "3", "4", "5", "6"})


class _DHCPClients:
    """The interfaces that take their IPv4 address from a DHCP server,
    each an ``add`` of ``/ip dhcp-client``.

    A line is read into the ``dhcp_client`` of the interface it names,
    which has a record made for it where no line before it made one: a
    default configuration names its WAN port here and nowhere else.
    One that is ``disabled=yes`` is left out and said.

    What a line that states no ``disabled=`` means is not the same on
    every release.  MikroTik's wiki, the manual of the releases before
    7, gives the default as ``yes``, and public exports of 6.42.7 and
    6.46.1 print ``disabled=no`` for the client of the default
    configuration; exports of 7.13.2 and 7.18.2 print no ``disabled=``
    for that same client, and one of 7.19.6 prints ``disabled=yes`` for
    a client that is off.  So on RouterOS 7 it is a client in force, and
    before it one that is off, left out and said with the others.  A
    text that names no release is read as RouterOS 7's, and a row says
    so.

    What a line states besides (whether the router takes its default
    route, its DNS and its NTP servers from the server, a script) has no
    place in the tree, and is said, a row a key
    (:class:`_SettingsNotPlaced`).
    """

    def __init__(self, version: str) -> None:
        self._release = version.split(".", 1)[0]
        #: The clients that are not in force, as :func:`left_out_rows`
        #: takes them.
        self.left_out: list[tuple[str, list[str]]] = []
        self._no_release: list[str] = []
        self._unread = 0
        self._settings = _SettingsNotPlaced(
            "/ip dhcp-client", _CLIENT_READ, _CLIENT_DEFAULTS, seven=self._release == "7",
        )

    def read(
        self,
        lines: list[str],
        iface_by_name: dict[str, CanonicalInterface],
        vrrp_scratch: dict[str, dict[str, Any]],
    ) -> None:
        """Read the lines of one ``/ip dhcp-client`` section.

        Args:
            lines: The section's lines.
            iface_by_name: The interfaces so far, by name.
            vrrp_scratch: The VRRP instances: such a name is a group of
                its parent and no interface of the tree.
        """
        for line in ticked(lines):
            kv = _parse_kv(line)
            name = kv.get("interface", "")
            if not line.startswith("add") or not name or name in vrrp_scratch:
                self._unread += 1
                continue
            label = _shown(name)
            state = kv.get("disabled", "").lower()
            if state in ("yes", "true") or (
                not state and self._release in _CLIENT_OFF_UNLESS_STATED
            ):
                self.left_out.append(("disabled-client", ["ip", "dhcp-client", label]))
                continue
            if not state and not self._release:
                self._no_release.append(label)
            iface_by_name.setdefault(
                name,
                CanonicalInterface(
                    name=name, interface_type=_infer_iface_type_from_name(name),
                ),
            ).dhcp_client = True
            self._settings.note(kv, label)

    def rows(self) -> list[str]:
        """The rows of ``dropped_tier3_sections``: each a reason, naming
        a few interfaces."""
        rows = []
        if self._no_release:
            rows.append(
                f"/ip dhcp-client {a_few_named(self._no_release)}: no disabled=, "
                "which is read as in force, as RouterOS 7 has it; the text names "
                "no release, and before RouterOS 7 such a client is off",
            )
        if self._unread:
            rows.append(
                f"/ip dhcp-client: {self._unread} line{'' if self._unread == 1 else 's'} "
                "that add no client to an interface; not translated",
            )
        return rows + self._settings.rows()


def _login_hosts(written: str) -> tuple[list[str], int]:
    """The networks a user's ``address=`` lets it log in from, and how
    many of what it names are no network.

    MikroTik gives the property as one address and mask or one IPv6
    prefix ("Host or network address from which the user is allowed to
    log in"), and a verbose export prints ``address=""`` for a user
    nobody set it on.  No list is documented; one between commas is read
    as each network it names.  A network of length 0 is every address,
    so no limit.
    """
    networks: list[str] = []
    unread = 0
    if not written:
        return networks, unread
    for part in ticked(written.split(",")):
        address, _, mask = part.strip().partition("/")
        try:
            network = ipaddress.ip_network(
                f"{address}/{mask}" if mask else address, strict=False,
            )
        except ValueError:
            unread += 1
            continue
        if "." in mask and str(network.netmask) != mask:
            # A mask of host bits (``0.0.0.255``), which
            # :mod:`ipaddress` takes for the network's own.
            unread += 1
        elif not network.prefixlen:
            return [], 0
        else:
            networks.append(str(network))
    return networks, unread


#: The policies of a user group that say how its users may log in, and
#: change nothing on the router themselves.  Any other is a right
#: (MikroTik, "User": https://help.mikrotik.com/docs/spaces/ROS/pages/8978504/User).
_LOGIN_POLICIES = frozenset({
    "local", "telnet", "ssh", "ftp", "winbox", "web", "password", "api",
    "rest-api", "romon", "dude", "tikapp",
})

#: The rights a shipped group is taken for: with all of these a user is
#: at the level :data:`_ROUTEROS_GROUP_TO_PRIVILEGE` gives the group.
_RIGHTS_OF_A_GROUP = {"full": {"write", "policy"}, "write": {"write"}}

#: The group a line of ``/user group`` changes: ``set full policy=...``
#: (group 1), or the same by ``set [ find name=full ]`` (group 2).  Not
#: a number (``set 0``, the place in a list the export does not hold) nor
#: the first of several (``set read,write``).
_SET_GROUP_RE = re.compile(
    r"set[^\S\n]+(?:([A-Za-z][\w-]*)(?![\w=,-])"
    r"|\[[^\S\n]*find[^\S\n]+name=\"?([A-Za-z][\w-]*)\"?[^\S\n]*\])"
)


def _narrowed_groups(lines: list[str]) -> frozenset[str]:
    """The shipped groups that ``/user group`` takes a right from.

    RouterOS ships ``full``, ``write`` and ``read``, which cannot be
    removed and can be changed: ``set full policy=!write,!policy`` leaves
    a group called ``full`` that configures nothing.  What a denied
    policy (``!<name>``) takes is a right unless it is one of
    :data:`_LOGIN_POLICIES`; ``write`` ships without ``policy``, the
    right to manage users.  A list that states policies and not the ones
    the group is taken for (:data:`_RIGHTS_OF_A_GROUP`) narrows it as
    well: no page of MikroTik's was found that says whether a policy left
    out of ``set`` stays, and an export states every one.  A line whose
    group cannot be told changes any of them.
    """
    narrowed: set[str] = set()
    for line in ticked(lines):
        if not line.startswith("set"):
            continue
        words = {
            word.strip() for word in _parse_kv(line).get("policy", "").split(",")
        } - {""}
        denied = {word[1:] for word in words if word.startswith("!")} - _LOGIN_POLICIES
        given = {word for word in words if not word.startswith("!")}
        named = _SET_GROUP_RE.match(line)
        group = (named.group(1) or named.group(2)) if named else ""
        if group == "write":
            denied -= {"policy"}
        rights = _RIGHTS_OF_A_GROUP.get(group or "full", set())
        if denied or (given and not rights <= given):
            narrowed |= {group} if group else set(_ROUTEROS_GROUP_TO_PRIVILEGE)
    return frozenset(narrowed)


def _parse_user(
    lines: list[str], intent: CanonicalIntent, narrowed: Set[str] = frozenset(),
) -> None:
    """Parse ``/user`` section entries into CanonicalLocalUser records.

    An account is what the last line leaves of it: a ``set``, ``disable``,
    ``enable`` or ``remove`` after its ``add`` is applied
    (:func:`~.later_lines.settle`).  Up to 0.8.2 only the ``add`` line was
    read, so an account that was limited further down had its first group,
    password and hosts on the target.  A later line that may limit an
    account (:func:`_may_limit_an_account`) and does not say which leaves
    out every account added before it, and a row says so.

    RouterOS ``/export`` intentionally omits password hashes (they
    live in a separate protected store), so a user of an export has an
    empty ``hashed_password``.  A ``password=`` on an ``add`` line -- a
    config written by hand, or this codec's own render -- is the
    password as typed (RouterOS hashes it itself), and is kept as the
    tree keeps a typed password: the bare value, as IOS-XE's
    ``password 0`` is.  Group membership maps to canonical privilege:
        full   -> 15 (admin)
        write  -> 10 (operator, elevated)
        read   -> 1  (operator, read-only)
        any custom group -> 1 (operator; unknown group treated as least-privileged)
        one of the three in *narrowed* -> 1: the config takes a right
          from the group (:func:`_narrowed_groups`), which no other
          router or platform is told

    An ``address=`` is the network the user may log in from
    (:func:`_login_hosts`).  One that is no network is not guessed at: a
    user with no other is not translated, since without a limit it could
    log in from anywhere, and a row counts both.  A user of
    ``disabled=yes`` is an account RouterOS logs nobody in with ("X -
    disabled" in the listing of ``/user``): it is in the tree as such,
    and no target but RouterOS is handed it
    (:mod:`netcanon.migration._disabled_accounts`).
    """
    unread_hosts = unlimited = 0
    users, unsettled, _told = settle(
        lines, _parse_kv, keys=_USER_KEYS,
        defaults={"disabled": "no", "comment": "", "group": None},
    )
    limiting = [line for line in unsettled if _may_limit_an_account(line)]
    in_doubt = max((line.before for line in limiting), default=0)
    left_out = sum(1 for number, kv in users.items() if number < in_doubt and kv.get("name"))
    if left_out:
        intent.dropped_tier3_sections.append(
            _accounts_in_doubt_row(limiting[0], left_out, len(users)))
    for number, kv in users.items():
        name = kv.get("name")
        if not name or number < in_doubt:
            continue
        allowed_from, unread = _login_hosts(kv.get("address", ""))
        unread_hosts += unread
        if unread and not allowed_from:
            unlimited += 1
            continue
        group = (kv.get("group") or "").lower()
        privilege = (
            1 if group in narrowed else _ROUTEROS_GROUP_TO_PRIVILEGE.get(group, 1)
        )
        intent.local_users.append(CanonicalLocalUser(
            name=name,
            privilege_level=privilege,
            # /export omits the password; one written on the line is
            # the password as typed.
            hashed_password=kv.get("password", ""),
            # The group the user is in, as written: RouterOS's own
            # name for the account's rights (netcanon/migration/_roles.py).
            role=kv.get("group") or "",
            allowed_from=allowed_from,
            disabled=kv.get("disabled", "").lower() in ("yes", "true"),
        ))
    if unread_hosts:
        intent.dropped_tier3_sections.append(
            f"/user: {unread_hosts} networks to log in from (address=) that "
            f"are no network are not read"
            + (f"; {unlimited} users with no other are not translated, since "
               f"without a limit each could log in from any host"
               if unlimited else "")
        )


#: What a line can state of an account (MikroTik, "User").
_USER_KEYS = (
    "address", "comment", "disabled", "group", "inactivity-policy",
    "inactivity-timeout", "name", "password",
)


def _may_limit_an_account(line: Unsettled) -> bool:
    """Whether *line* may take something from the account it changes.

    A new password is a limit too: whoever knows the old one is kept out.
    A comment, a new name, ``enable``, the group ``full`` and the end of
    a limit to some hosts take nothing.
    """
    if line.command != "set":
        return line.command != "enable"
    nothing_taken = {"disabled": "no", "group": "full", "address": ""}
    return any(
        value != nothing_taken.get(key)
        for key, value in line.values.items() if key not in ("comment", "name")
    )


def _accounts_in_doubt_row(line: Unsettled, left_out: int, stated: int) -> str:
    """The row for the accounts *line* may have limited."""
    row = (
        f"/user: {line.said('account')}; not translated: the {left_out} "
        f"account(s) added before it"
    )
    if left_out == stated:
        row += (
            ".  No account of the text is in the output: add one before you use it"
        )
    return row


_ROUTEROS_GROUP_TO_PRIVILEGE = {
    "full": 15,
    "write": 10,
    "read": 1,
}


#: RouterOS auth-protocol → canonical auth_protocol short form: every
#: value the CLI reference lists (MD5, SHA1, SHA256, SHA384, SHA512).
_MT_AUTH_MAP = {
    "md5": "md5",
    "sha1": "sha",
    "sha256": "sha256",
    "sha384": "sha384",
    "sha512": "sha512",
}
#: RouterOS encryption-protocol → canonical priv_protocol short form:
#: every value the CLI reference lists (DES, AES -- AES-128 -- and
#: AES256), and the ``-cfb`` names an earlier release may print.
_MT_PRIV_MAP = {
    "des": "des",
    "aes": "aes128",
    "aes256": "aes256",
    "aes-128-ccm": "aes128",
    "aes-128-cfb": "aes128",
    "aes-192-cfb": "aes192",
    "aes-256-cfb": "aes256",
}


def _parse_snmp_community(
    lines: list[str], intent: CanonicalIntent, communities: Communities,
    users_limited: set[str],
) -> tuple[int, list[str], list[str]]:
    """Parse ``/snmp community set [ find default=yes ] name=X``
    + ``add name=Y`` lines.

    A record is what the last line leaves of it (:func:`~.later_lines.settle`),
    the one the router ships included, which it lists first, as number 0
    (MikroTik, SNMP).  Up to 0.8.2 a line that gives no ``name=`` was passed over,
    so a community limited by ``set ops addresses=...`` or ``disable ops``
    was answered to every host on the target.  A later line that may limit
    a record (:func:`_may_limit_a_community`) and does not say which leaves
    out every record in force that was added before it, and a row says so.

    RouterOS keeps v1/v2c communities and SNMPv3 users in one menu, and
    a record's ``security`` says which it is (MikroTik, SNMP):

    * ``none``, the default -- the name alone grants access, as a
      v1/v2c community: stated to *communities*, which the caller reads
      after the last section.
    * ``authorized`` (authNoPriv) or ``private`` (authPriv) -- an
      SNMPv3 user, which answers no v1 or v2c request
      (:attr:`CanonicalSNMP.v3_users`, :func:`_v3_user`).

    Whether a line prints an ``authentication-protocol`` says nothing:
    an export that prints every property prints the default record's
    (``MD5``, ``DES``) under ``security=none``, and read by that the
    router's community was a v3 user with no key and the tree had no
    community.

    A community reads (``read-access``, ``yes`` by default) and does
    not write (``write-access``, ``no`` by default) (MikroTik, SNMP).
    It answers only the addresses its ``addresses`` allows: one IPv4
    network there is read as the community's ``clients``
    (:mod:`netcanon.migration._snmp_clients`).  One whose ``addresses``
    are anything else that is not every address, or that does not read,
    is restricted, and one that is ``disabled`` is not in force: neither
    is read, and a row counts them.

    An SNMPv3 user that is ``disabled`` is not in force either: it is
    not read, and the caller's row counts it.  Up to 0.8.2 it was read
    as a user in force.  One whose ``addresses`` are not every address,
    or that has ``read-access=no``, is named in *users_limited*: the tree
    has no form for either, and the caller leaves the user out with every
    trap host sent as it.

    Returns:
        How many SNMPv3 user records of *lines* are disabled; the row for
        the records left out, if any; and the row for the shipped record,
        where no line gives its name (:func:`_built_in_community_rows`).
    """
    disabled = left_out = 0
    records, unsettled, told = settle(
        lines, _parse_kv, shipped=[{"default": "yes", "name": "public"}],
        keys=_COMMUNITY_KEYS,
        defaults={
            "default": "no", "disabled": "no", "comment": "", "security": "none",
            "read-access": "yes", "write-access": "no",
        },
        shipped_is_0=True,
    )
    limiting = [line for line in unsettled if _may_limit_a_community(line)]
    in_doubt = max((line.before for line in limiting), default=0)
    for number, kv in records.items():
        name = kv.get("name")
        if not name or number not in told:
            continue
        if intent.snmp is None:
            intent.snmp = CanonicalSNMP()
        if number < in_doubt and kv.get("disabled", "").strip().lower() not in ("yes", "true"):
            left_out += 1
            continue
        level = kv.get("security", "").strip().lower()
        if level in _V3_LEVELS:
            if kv.get("disabled", "").strip().lower() in ("yes", "true"):
                disabled += 1
                continue
            intent.snmp.v3_users.append(
                _v3_user(name, kv, privacy=_V3_LEVELS[level]),
            )
            if (
                kv.get("read-access", "").strip().lower() in ("no", "false")
                or _clients_of(kv.get("addresses", "").strip().lower()) is not None
            ):
                users_limited.add(name)
        else:
            communities.state(name, *_community_says(kv))
    in_doubt_rows = [
        f"/snmp community: {limiting[0].said('record')}; not translated: the "
        f"{left_out} community or SNMPv3 user record(s) added before it"
    ] if left_out else []
    # A line that states the shipped record's own name speaks of it.
    named = 0 in told or any(records[n].get("name") == "public" for n in told if n in records)
    built_in = _built_in_community_rows(records[0]) if 0 in records and not named else []
    return disabled, in_doubt_rows, built_in


#: What a line can state of a record (MikroTik, "SNMP community").
_COMMUNITY_KEYS = (
    "addresses", "authentication-password", "authentication-protocol", "comment",
    "default", "disabled", "encryption-password", "encryption-protocol", "name",
    "read-access", "security", "write-access",
)


def _may_limit_a_community(line: Unsettled) -> bool:
    """Whether *line* may take something from the record it changes.

    A new name is a limit: the name is what lets a v1/v2c client in, and
    the old one is given up.  A comment, ``enable``, every address and
    the right to read or write take nothing.
    """
    if line.command != "set":
        return line.command != "enable"
    nothing_taken = {"disabled": "no", "read-access": "yes", "write-access": "yes"}
    return any(
        _clients_of(value.strip().lower()) is not None if key == "addresses"
        else value != nothing_taken.get(key)
        for key, value in line.values.items() if key != "comment"
    )


#: The ``security`` levels of a record that is an SNMPv3 user, each
#: with whether it encrypts: ``authorized`` is authNoPriv and
#: ``private`` authPriv, and neither answers a v1 or v2c request
#: (MikroTik, SNMP: https://manual.mikrotik.com/docs/cli-reference/snmp/community/).
_V3_LEVELS = {"authorized": False, "private": True}


def _v3_user(name: str, kv: dict[str, str], *, privacy: bool):
    """The SNMPv3 user a ``/snmp community`` record of a security
    level is.

    A protocol the line does not print is the router's default --
    ``MD5`` for authentication, ``DES`` for encryption (MikroTik,
    SNMP) -- and the encryption settings are read only under
    ``private``: under ``authorized`` an export still prints them, and
    they encrypt nothing.
    """
    from ...canonical.intent import CanonicalSNMPv3User  # lazy local import

    auth = kv.get("authentication-protocol", "").strip().lower() or "md5"
    user = CanonicalSNMPv3User(
        name=name,
        auth_protocol=_MT_AUTH_MAP.get(auth, auth),
        auth_passphrase=kv.get("authentication-password", ""),
    )
    if privacy:
        priv = kv.get("encryption-protocol", "").strip().lower() or "des"
        user.priv_protocol = _MT_PRIV_MAP.get(priv, priv)
        user.priv_passphrase = kv.get("encryption-password", "")
    return user


def _built_in_community_rows(record: Mapping[str, str]) -> list[str]:
    """The row for the record ``/snmp community`` holds from the factory,
    where no line of the text gives its name and SNMP is on: none where
    it answers no one.

    RouterOS has a community of its own, named ``public``, read-only,
    answered to every address (MikroTik, SNMP), and an export leaves out
    what is at its default: a router that never renamed it, or changed
    only another of its settings, prints no line that names it.  The
    parser reads no community from such a text, so no output lets that
    name in.  Up to 0.8.2 no row said that the source answers it.
    """
    def said(key: str) -> str:
        return record.get(key, "").strip().lower()

    if said("disabled") in ("yes", "true") or said("read-access") in ("no", "false"):
        return []
    access = "read-write" if said("write-access") in ("yes", "true") else "read-only"
    version = "SNMPv3" if said("security") in _V3_LEVELS else "v1/v2c"
    hosts = (
        "every address" if _clients_of(said("addresses")) is None
        else "the hosts of a list"
    )
    return [
        f"/snmp community: the router's built-in record answers {version} "
        f"queries, {access}, from {hosts}, and no line of the text gives "
        "its name; not translated, so the output gives no access by it"
    ]


#: What ``addresses`` of a community is where it admits every host.
_EVERY_ADDRESS = frozenset({"::/0", "0.0.0.0/0"})


def _community_says(
    kv: dict[str, str],
) -> tuple[bool | None, str, list[str] | object | None]:
    """What one ``/snmp community`` line says of its community, for
    :meth:`.._helpers.Communities.state`: its access where the line
    states ``write-access``, the networks it is answered from where the
    line states ``addresses`` (:func:`_clients_of`), and why it is not
    read where the line disables or restricts it otherwise."""
    def said(key: str) -> str:
        return kv.get(key, "").strip().lower()

    if said("disabled") in ("yes", "true"):
        return None, "disabled on the source, so not in force", CLIENTS_NOT_STATED
    clients = _clients_of(said("addresses")) if "addresses" in kv else CLIENTS_NOT_STATED
    if (
        clients is _NOT_A_LIST
        or said("read-access") in ("no", "false")
        # A level this parser does not know (the two it knows are v3
        # users, :data:`_V3_LEVELS`): not taken for a community.
        or said("security") not in ("", "none")
    ):
        return None, RESTRICTED, CLIENTS_NOT_STATED
    write = said("write-access")
    if write in ("yes", "true"):
        return True, "", clients
    if write in ("no", "false"):
        return False, "", clients
    return None, "", clients


#: What :func:`_clients_of` answers for an ``addresses`` the tree has no
#: form for.
_NOT_A_LIST = object()


def _clients_of(addresses: str) -> list[str] | object | None:
    """The networks an ``addresses`` value answers a community from.

    ``None`` where it is every address (or empty), and a list of one for
    ONE IPv4 address or network (MikroTik, SNMP community: the addresses
    allowed to use the community; a request from any other gets no
    reply), host bits cleared as the FortiOS parser clears them.  Any
    other value is :data:`_NOT_A_LIST`: several networks (no page shows
    what a community of several answers, or that an export prints one),
    or an IPv6 one (no other target's list holds IPv6 yet), and the
    community is left out.
    """
    parts = {a.strip() for a in addresses.split(",") if a.strip()}
    if parts <= _EVERY_ADDRESS:
        return None
    if len(parts) != 1:
        return _NOT_A_LIST
    try:
        network = ipaddress.IPv4Network(parts.pop(), strict=False)
    except ValueError:
        return _NOT_A_LIST
    return [str(network)]


#: The routing table every route is in, and every gateway resolved
#: in, where none is named: "By default, all services use the main
#: table", and a gateway with no table "appended @name after the
#: gateway IP" is resolved there (MikroTik, VRF:
#: https://manual.mikrotik.com/docs/7.25/user-guides/routing-and-networking-protocols/vrf/).
_MAIN_TABLE = "main"

#: RouterOS 6's ``type=`` for a route that discards what it matches
#: (``blackhole``, ``unreachable``, ``prohibit``); RouterOS 7 writes a
#: ``blackhole`` flag instead.  A ``blackhole`` route discards
#: silently, and the two others answer with an ICMP error: only the
#: first is the tree's route that discards (a route out of
#: :data:`~netcanon.migration.canonical.intent.DISCARD_HOP`).
_DISCARDING_TYPES = frozenset({"blackhole", "unreachable", "prohibit"})
_SILENT = "blackhole"

#: The words an ``add`` line of a route section may hold that are no
#: ``key=value``: the verb, and RouterOS 7's ``blackhole`` flag.  Any
#: other such word is a flag the parser does not read, and the route is
#: left out and said (:class:`_RoutesLeftOut`).  RouterOS 7 has no
#: ``type=``; a bare ``unreachable`` or ``prohibit`` is not a form
#: MikroTik's manual gives for it, and up to 0.8.2 such a line was a
#: route with no next hop and no row.
_ROUTE_WORDS = frozenset({"add", _SILENT})

#: The sections of static routes: "To add or remove routes /ip(ipv6)
#: route menus should be used", ``/ip route`` listing the IPv4 routes
#: and ``/ipv6 route`` the IPv6 ones (MikroTik, IP Routing:
#: https://help.mikrotik.com/docs/spaces/ROS/pages/328084/IP+Routing).
#: Up to 0.7.7 no ``/ipv6 route`` was read, and an IPv6 route of a
#: RouterOS config was lost with nothing said.
_ROUTE_SECTIONS = ("/ip route", "/ipv6 route")

#: What a route that states no ``dst-address=`` is a route to.  A
#: RouterOS 6 export prints a default route as ``add distance=1
#: gateway=<address>``, the value left out because it is the default
#: one (two exports of 6.38 and 6.49 on MikroTik's forum; the default
#: itself is from an excerpt of MikroTik's table of route properties).
#: That ``/ipv6 route`` does the same is inferred.
_DEFAULT_ROUTE = {"/ip route": "0.0.0.0/0", "/ipv6 route": "::/0"}

#: The settings of a route.  A line with no ``dst-address=`` is a
#: default route only where it holds nothing else: a policy rule
#: (``action=``, ``table=``, ``src-address=``) states no destination
#: either, and ``copy-from=`` takes one from another route.  A setting
#: missing here costs the route, which a row counts; it never makes a
#: route nobody wrote.
#: The RouterOS 7 names are MikroTik's, the same for both menus
#: (https://manual.mikrotik.com/docs/7.25/cli-reference/ip/route/), with
#: ``comment`` and ``disabled``, which any line can hold.  ``type`` is
#: the RouterOS 6 form of ``blackhole`` (MikroTik, "Moving from ROSv6 to
#: ROSv7").  NOT CONFIRMED, from memory: ``routing-mark``, ``route-tag``
#: and the ``bgp-`` ones of RouterOS 6; no MikroTik page read lists them.
_SETTINGS_OF_A_ROUTE = frozenset({
    "bgp-as-path", "bgp-atomic-aggregate", "bgp-communities", "bgp-local-pref",
    "bgp-med", "bgp-origin", "bgp-prepend", "blackhole", "check-gateway",
    "comment", "disabled", "distance", "gateway", "pref-src", "route-tag",
    "routing-mark", "routing-table", "scope", "suppress-hw-offload",
    "target-scope", "type", "vrf-interface",
})


#: The menus a VRF is configured in, each with the key that names the
#: VRF: ``/ip vrf add interfaces=ether2 name=red`` on RouterOS 7
#: (MikroTik, "Virtual Routing and Forwarding (VRF)":
#: https://manual.mikrotik.com/docs/7.25/user-guides/routing-and-networking-protocols/vrf/)
#: and ``/ip route vrf add interfaces=ether2 routing-mark=red`` on
#: RouterOS 6.  NOT CONFIRMED: the second; no MikroTik page read shows
#: it.  It is read as the first is, the reading that carries less.
_VRF_MENUS = {"/ip vrf": "name", "/ip route vrf": "routing-mark"}

#: ``interfaces=all``: every interface no earlier entry has.
_ALL_INTERFACES = "all"

#: The interface lists RouterOS has of its own, beside ``all``: no line
#: of a config says what is in one.  NOT CONFIRMED, as every list in a
#: VRF.
_LISTS_OF_ITS_OWN = frozenset({"dynamic", "static"})

_NO_VRF_READ = "no VRF of a RouterOS config is read"


class _VRFMembers:
    """The interfaces a RouterOS config puts in a VRF, and what is said
    of each.

    A VRF is a list of interfaces, and the connected routes of each go
    to the VRF's own table (the page at :data:`_VRF_MENUS`).  The parser
    reads no VRF, and the output puts nothing in one: written with its
    addresses, such an interface is in the one table of the output,
    connected to every other, where the source keeps it apart.  Up to
    0.8.2 it was, in jobs that said ``completed``.  So the interface
    keeps its record -- name, comment, state, MTU, type, tag, bond --
    and its IPv4 and IPv6 addresses, its DHCP client, its VRRP groups,
    the DHCP pools on it and the routes whose gateway is the interface
    are left out, as the FortiOS parser leaves out those of ``set vrf
    <id>``.  One row says which, and holds the job ``partial``
    (:func:`~netcanon.migration._tier3_detection.row_that_holds_the_job`).

    * "The matching is done starting from the top entry" (the same
      page): an interface two entries name is the first one's.
    * ``interfaces=all`` is every interface no earlier entry has.  They
      are in one VRF together, so nothing the source keeps apart is
      joined by writing them in one table: they keep their addresses,
      and a row says so.  An entry below it matches nothing.
    * ``main`` is the global table, and the page prints it as
      ``name="main" interfaces=all``.  An interface an entry gives to
      ``main`` keeps everything, and ``main`` with ``all`` says nothing.
    * NOT CONFIRMED, since the page does not show it: that the name of
      an interface list (``/interface list``) stands for its members.
      Read so, with the members of a disabled entry among them, the
      reading that carries less.
    * NOT CONFIRMED: that an entry may be ``disabled=yes``, which is
      then not in force.  Its interfaces keep their addresses, since
      the global table is where they are without it; a row says so.
    * NOT CONFIRMED: the table of a VLAN interface on a port that is in
      a VRF, where no entry names the VLAN interface itself.  It keeps
      its addresses, and a row names it and its port, to be looked at.
      A VRRP group is left out with its VRRP interface or with the port
      it is on, whichever is named.

    Each of the rows holds the job.  Every list is read once: an entry
    that names again what an earlier one has adds nothing.
    """

    def __init__(self) -> None:
        #: Each interface that is in a VRF, to the VRF's name.
        self.of: dict[str, str] = {}
        self._entries: list[tuple[str, str, list[str]]] = []
        self._lists: dict[str, list[str]] = {}
        #: The interface lists whose members no line states, or not all.
        self._not_stated: set[str] = set(_LISTS_OF_ITS_OWN)
        #: What each row names, by menu: the interfaces, the interface
        #: lists, the VRF of ``all``, the disabled VRFs.
        self._named: dict[str, list[str]] = {menu: [] for menu in _VRF_MENUS}
        self._by_list: dict[str, list[str]] = {menu: [] for menu in _VRF_MENUS}
        #: The names of :attr:`_not_stated` a VRF has, each with its label.
        self._open: dict[str, list[tuple[str, str]]] = {menu: [] for menu in _VRF_MENUS}
        self._all: dict[str, str] = {}
        self._disabled: dict[str, list[str]] = {menu: [] for menu in _VRF_MENUS}

    def read(self, sections: Iterable[tuple[str, list[str]]]) -> None:
        """Read every entry of the config, whatever menu comes first."""
        for section, lines in sections:
            if section == "/interface list":
                for line in ticked(lines):
                    kv = _parse_kv(line)
                    if kv.get("name") and kv.get("include"):
                        self._not_stated.add(kv["name"])
            elif section == "/interface list member":
                for line in ticked(lines):
                    kv = _parse_kv(line)
                    if line.startswith("add") and kv.get("list") and kv.get("interface"):
                        self._lists.setdefault(kv["list"], []).append(kv["interface"])
            elif section in _VRF_MENUS:
                for line in ticked(lines):
                    self._entry(section, line)
        for menu, vrf, names in ticked(self._entries):
            if vrf != _MAIN_TABLE and _ALL_INTERFACES in names:
                self._all[menu] = vrf
                break
            for name in ticked(names):
                self._put(menu, vrf, name)

    def _entry(self, menu: str, line: str) -> None:
        """One line of a VRF menu, as an entry where it names an
        interface."""
        kv = _parse_kv(line)
        names = [name.strip() for name in kv.get("interfaces", "").split(",") if name.strip()]
        if not names or not line.startswith(("add", "set")):
            return
        found = _FIND_NAME_RE.search(line)
        vrf = kv.get(_VRF_MENUS[menu]) or (_found(found) if found else "")
        if _ALL_INTERFACES in names and (vrf == _MAIN_TABLE or line.startswith("set")):
            return
        if kv.get("disabled", "").lower() in ("yes", "true"):
            self._disabled[menu].append(_shown(vrf))
            return
        self._entries.append((menu, vrf, names))

    def _put(self, menu: str, vrf: str, name: str) -> None:
        """Put *name*, and the members of the interface list of that
        name, in *vrf*, where no earlier entry has them."""
        if name in self.of:
            return
        listed = self._lists.get(name)
        self.of[name] = vrf
        if vrf != _MAIN_TABLE:
            label = f"{_shown(name)} ({_shown(vrf)})"
            if name in self._not_stated:
                self._open[menu].append((name, label))
            if listed:
                self._by_list[menu].append(label)
            elif name not in self._not_stated:
                self._named[menu].append(label)
        for member in ticked(listed or ()):
            if member not in self.of:
                self.of[member] = vrf
                if vrf != _MAIN_TABLE:
                    self._named[menu].append(f"{_shown(member)} ({_shown(vrf)})")

    def holds(self, name: str) -> bool:
        """Whether *name* is an interface in a VRF other than ``main``."""
        return self.of.get(name, _MAIN_TABLE) != _MAIN_TABLE

    def on_a_member(self, parents: dict[str, str]) -> list[tuple[str, str]]:
        """Each interface of *parents* (an interface to the one it is
        on) that no entry names and that is on one in a VRF, directly
        or through others, with the one in a VRF.  None where an entry
        has ``interfaces=all``: they are in that one's VRF, and its row
        says so."""
        if self._all:
            return []
        children: dict[str, list[str]] = {}
        for name, parent in ticked(parents.items()):
            children.setdefault(parent, []).append(name)
        found: dict[str, str] = {}
        reached = [name for name in self.of if self.holds(name)]
        # By index: the list grows as it is walked, and ``ticked`` walks
        # a copy.
        at = 0
        while at < len(reached):
            tick()
            parent = reached[at]
            at += 1
            for name in ticked(children.get(parent, ())):
                if name not in found and name not in self.of:
                    found[name] = found.get(parent, parent)
                    reached.append(name)
        return list(found.items())

    def leave_out(self, iface_by_name: dict[str, CanonicalInterface]) -> None:
        """Leave out what each interface in a VRF routes; its record
        stays."""
        for name in ticked(self.of):
            iface = iface_by_name.get(name)
            if iface is None or not self.holds(name):
                continue
            iface.ipv4_addresses = []
            iface.ipv6_addresses = []
            iface.dhcp_client = False
            iface.vrrp_groups = []

    def rows(self, on_a_member: list[tuple[str, str]], known: Set[str]) -> dict[str, list[str]]:
        """The rows of ``dropped_tier3_sections``, by menu, each naming
        a few interfaces; none for a menu that puts nothing in a VRF.

        Args:
            on_a_member: What :meth:`on_a_member` found.
            known: The names of the config's interfaces: one an entry
                names that is not among them is said to be none.
        """
        by_menu: dict[str, list[str]] = {menu: [] for menu in _VRF_MENUS}
        for menu, rows in by_menu.items():
            # An interface may have the name of such a list; its
            # addresses are left out, and it is named as one.
            named = self._named[menu] + [
                label for name, label in ticked(self._open[menu])
                if name in known and name not in self._lists
            ]
            not_stated = [label for name, label in ticked(self._open[menu]) if name not in known]
            if named:
                rows.append(
                    f"{menu} {a_few_named(named)}: an interface in a "
                    f"VRF, and {_NO_VRF_READ}; its addresses, DHCP client, DHCP "
                    "pools and VRRP groups, and the routes out of it, are not "
                    "translated"
                )
            if self._by_list[menu]:
                rows.append(
                    f"{menu} {a_few_named(self._by_list[menu])}: the name of an "
                    "interface list, read as each interface in it (MikroTik's "
                    "manual does not say that a VRF takes one); their addresses "
                    "are not translated"
                )
            if not_stated:
                rows.append(
                    f"{menu} {a_few_named(not_stated)}: an interface list whose "
                    "interfaces are not all on /interface list member lines of its "
                    "own (include=, or a list RouterOS makes); the addresses of "
                    "the others are written in the global table: check their VRF"
                )
            if menu in self._all:
                rows.append(
                    f"{menu} interfaces=all ({_shown(self._all[menu])}): every "
                    "interface no entry above it names is in this VRF, and "
                    f"{_NO_VRF_READ}; their addresses are written in the global "
                    "table"
                )
            if self._disabled[menu]:
                rows.append(
                    f"{menu} {a_few_named(self._disabled[menu])}: disabled=yes, "
                    "read as a VRF that is not in force (MikroTik's manual does "
                    "not say); the addresses of its interfaces are written in "
                    "the global table"
                )
        said = [menu for menu, rows in by_menu.items() if rows]
        unknown = [name for name in ticked(self.of) if self.holds(name) and name not in known]
        absent = [
            _shown(name) for name in unknown
            if name not in self._lists and name not in self._not_stated
        ]
        if absent:
            by_menu[said[0]].append(
                f"{said[0]} {a_few_named(absent)}: named by a VRF, and no line "
                "that is read sets anything on an interface of that name (an "
                "export prints none for a port at its defaults); it is not in "
                "the output"
            )
        if on_a_member:
            # The addresses ARE in the output, so the row says which
            # interfaces to look at however many there are: by what
            # they are on.
            ports = list(dict.fromkeys(_shown(port) for _name, port in on_a_member))
            by_menu[said[0]].append(
                f"{said[0]} {a_few_named(ports)}: every VLAN interface on an "
                "interface that is in a VRF, itself or through another VLAN "
                f"interface, and that no VRF names ({len(on_a_member)}); which "
                "table such a one is in is not established, and its addresses "
                "are written in the global table: check its VRF"
            )
        return {
            menu: [row_that_holds_the_job(row) for row in rows]
            for menu, rows in by_menu.items()
        }


class _RoutesLeftOut:
    """The routes of one section of :data:`_ROUTE_SECTIONS` the
    parser reads and does not translate, and the rows that say so.

    * ``disabled=yes`` -- the router holds the route and does not
      install it: left out, a row of :func:`left_out_rows` each.
    * A route in a routing table other than ``main`` (``routing-table=``
      on RouterOS 7, ``routing-mark=`` on 6), or with a gateway
      resolved in one (``<gateway>@<table>``) -- a VRF's route.  The
      parser reads no VRF of a RouterOS config, and in the one table of
      the output such a route would carry traffic the source keeps
      apart (MikroTik warns that a gateway resolved in another VRF
      leaks traffic between them).  One row counts them.
    * A route whose gateway is an interface in a VRF, or an address on
      one (``10.0.0.1%ether2``) -- the interface is written without its
      addresses (:class:`_VRFMembers`), and the route would join its
      VRF to the one table of the output.  One row counts them.
    * A route that discards and answers with an ICMP error (RouterOS
      6's ``type=unreachable|prohibit``), or one that discards and
      names a gateway as well -- the tree's route that discards
      answers nothing and has no gateway, and without its flag such a
      route is a route to nowhere, or, with a gateway, a route that
      forwards.  One row counts them.  A ``blackhole`` route with no
      gateway is the tree's route that discards, and is translated.
    * A route whose line holds a word that is no ``key=value`` and not
      ``blackhole`` (:data:`_ROUTE_WORDS`) -- a flag the parser does
      not read, which may change what the route does as ``blackhole``
      does.  One row counts them, and names no word.
    * A line with no destination that is no default route
      (:func:`_destination`).  One row counts them.
    * A route that states no gateway and does not discard.  The tree
      has no form for a route to nowhere in particular, and no target
      writes one.  One row counts them.
    """

    def __init__(self, section: str) -> None:
        self.section = section
        #: The words of the section, as a row of a disabled route
        #: names them (``ipv6 route``).
        self.words = section.lstrip("/").split()
        self.disabled: list[tuple[str, list[str]]] = []
        self.elsewhere = 0
        self.out_of_a_vrf = 0
        self.discarding = 0
        self.unread = 0
        self.no_destination = 0
        self.no_gateway = 0
        #: Whether one of those states a gateway, or discards, and is
        #: not disabled: it may be a default route in force.
        self.may_be_a_default = False

    def rows(self) -> list[str]:
        """The rows, in a bounded number: the disabled routes through
        :func:`left_out_rows`, the others one row a kind.  Those are in
        force on the router, so their rows hold the job; a line with no
        destination does where it states a gateway or discards."""
        rows = left_out_rows(self.disabled, rest="disabled-route")
        if self.elsewhere:
            rows.append(row_that_holds_the_job(
                f"{self.section}: {self.elsewhere} route(s) in a routing table "
                "other than main, or with a gateway resolved in one "
                "(gateway=<address>@<table>): the routes of a VRF, and no "
                "VRF of a RouterOS config is read; not translated"
            ))
        if self.out_of_a_vrf:
            rows.append(row_that_holds_the_job(
                f"{self.section}: {self.out_of_a_vrf} route(s) whose gateway "
                "is an interface in a VRF, and no VRF of a RouterOS config is "
                "read; not translated"
            ))
        if self.discarding:
            rows.append(row_that_holds_the_job(
                f"{self.section}: {self.discarding} unreachable or prohibit "
                "route(s), or blackhole route(s) that name a gateway: the "
                "tree's route that discards answers nothing and names no "
                "gateway; not translated"
            ))
        if self.unread:
            rows.append(row_that_holds_the_job(
                f"{self.section}: {self.unread} route(s) with a word that is "
                "no key=value and not blackhole: a flag the parser does not "
                "read; not translated"
            ))
        if self.no_gateway:
            rows.append(row_that_holds_the_job(
                f"{self.section}: {self.no_gateway} route(s) that state no "
                "gateway: the tree has no form for a route with no next hop; "
                "not translated"
            ))
        if self.no_destination:
            row = (
                f"{self.section}: {self.no_destination} line(s) with no "
                "destination that are not read as a default route (no gateway, "
                "an empty dst-address, or a setting that is not a route's own); "
                "not translated"
            )
            rows.append(row_that_holds_the_job(row) if self.may_be_a_default else row)
        return rows


def _destination(line: str, kv: dict[str, str], section: str) -> str:
    """The destination of the ``add`` *line* of *section*: the one it
    states, or the default route where it states none, is a route by
    every setting it holds (:data:`_SETTINGS_OF_A_ROUTE`) and has a
    gateway or discards.  ``""`` for any other line."""
    if "dst-address" in kv:
        return kv["dst-address"]
    if kv.keys() <= _SETTINGS_OF_A_ROUTE and (kv.get("gateway") or _discards(line, kv)):
        return _DEFAULT_ROUTE[section]
    return ""


def _parse_ip_route(
    lines: list[str], intent: CanonicalIntent, left_out: _RoutesLeftOut,
    vrfs: _VRFMembers,
) -> None:
    """Parse ``add dst-address=... gateway=...`` static routes, of
    ``/ip route`` or ``/ipv6 route`` (*left_out* says which).  A route
    that states no ``dst-address=`` is the default route
    (:func:`_destination`).

    A route the tree cannot hold as the router holds it is left out
    and said (:class:`_RoutesLeftOut`).  A gateway resolved in the main
    table (``192.0.2.1@main``) is that gateway: ``main`` is where a
    gateway that names no table is resolved.  A list of gateways
    (``gateway=10.0.0.1,10.0.0.2``) is an ECMP route -- "ECMP (Equal
    cost multi-path) routes have multiple gateways (next-hop) values"
    (MikroTik, IP Routing:
    https://help.mikrotik.com/docs/spaces/ROS/pages/328084/IP+Routing)
    -- and the tree holds one next hop a route, so it is a route a
    gateway, each gateway once: the form RouterOS 7 itself writes ECMP
    in ("Multiple equally preferred routes to the same destination
    ... grouped together automatically", the same page), and the one
    every other platform reads as ECMP.  A route a gateway is many
    routes from few bytes, so every line is charged as the routes it
    makes BEFORE they are made (``routes``).
    """
    for line in ticked(lines):
        if not line.startswith("add"):
            continue
        kv = _parse_kv(line)
        dest = _destination(line, kv, left_out.section)
        off = kv.get("disabled", "").lower() in ("yes", "true")
        if not dest:
            left_out.no_destination += 1
            left_out.may_be_a_default |= not off and bool(kv.get("gateway") or _discards(line, kv))
            continue
        if off:
            left_out.disabled.append(("disabled-route", [*left_out.words, dest]))
            continue
        table = kv.get("routing-table") or kv.get("routing-mark") or _MAIN_TABLE
        if table != _MAIN_TABLE:
            left_out.elsewhere += 1
            continue
        if _has_unread_flag(line):
            left_out.unread += 1
            continue
        # RouterOS admin distance (``distance=<n>``, default 1).  Landed on
        # CanonicalStaticRoute.metric so a floating static (e.g.
        # ``distance=250``) round-trips instead of silently reparsing to 0.
        distance_raw = kv.get("distance", "")
        metric = int(distance_raw) if distance_raw.isdigit() else 0
        comment = kv.get("comment", "")
        discards = _discards(line, kv)
        if discards == _SILENT and not kv.get("gateway"):
            charge("routes", 1, dest)
            intent.static_routes.append(CanonicalStaticRoute(
                destination=dest, interface=DISCARD_HOP, metric=metric,
                description=comment,
            ))
            continue
        if discards:
            left_out.discarding += 1
            continue
        gateways = _gateways(kv.get("gateway", ""))
        if gateways is None:
            left_out.elsewhere += 1
            continue
        if not gateways:
            left_out.no_gateway += 1
            continue
        if any(vrfs.holds(gateway.rpartition("%")[2]) for gateway in gateways):
            left_out.out_of_a_vrf += 1
            continue
        charge("routes", len(gateways), dest)
        for gateway in gateways:
            intent.static_routes.append(_the_route(dest, gateway, metric, comment))


def _has_unread_flag(line: str) -> bool:
    """Whether the ``add`` line holds a word that is no ``key=value``
    and not one of :data:`_ROUTE_WORDS`."""
    return any(word not in _ROUTE_WORDS for word in _KV_RE.sub(" ", line).split())


def _discards(line: str, kv: dict[str, str]) -> str:
    """How the ``add`` line discards what it matches, or ``""`` where
    it does not: RouterOS 7's ``blackhole`` flag (a word of the line
    that is no ``key=value``, or ``blackhole=yes``), or RouterOS 6's
    ``type=blackhole|unreachable|prohibit``, by the word (``blackhole``
    alone is silent: :data:`_SILENT`)."""
    kind = kv.get("type", "").lower()
    if kind in _DISCARDING_TYPES:
        return kind
    if kv.get("blackhole", "").lower() in ("yes", "true"):
        return _SILENT
    return _SILENT if "blackhole" in _KV_RE.sub(" ", line).split() else ""


def _gateways(gateway_raw: str) -> list[str] | None:
    """The gateways of a route's ``gateway=`` value, each once, without
    the ``@main`` a gateway resolved in the main table may carry; or
    ``None`` where one is resolved in another table.

    An empty place in a list (``a,,b``) names no gateway, and neither
    does an empty value: the list is empty for a route that names none.
    """
    gateways: list[str] = []
    seen: set[str] = set()
    for written in gateway_raw.split(","):
        gateway, at, table = written.rpartition("@") if "@" in written else (written, "", "")
        if at and table != _MAIN_TABLE:
            return None
        if gateway and gateway not in seen:
            seen.add(gateway)
            gateways.append(gateway)
    return gateways


def _the_route(
    dest: str, gateway_raw: str, metric: int, description: str,
) -> CanonicalStaticRoute:
    """The route to *dest* through ONE gateway of its ``gateway=``
    value (:func:`_gateways`)."""
    # (#9) RouterOS combines an IP next-hop and an egress interface
    # into one ``gateway=<ip>%<iface>`` argument (also the shape of an
    # IPv6 link-local scoped next-hop, ``fe80::1%ether1``).  render.py
    # emits exactly this form, but parse used to store the whole token
    # in ``gateway`` — so cross-vendor targets got an invalid next-hop
    # (`ip route 0.0.0.0 0.0.0.0 192.168.88.1%ether1`) and the codec's
    # own emission reparsed asymmetrically.  Split on ``%`` into the
    # two canonical fields we already expose.
    gw, sep, egress = gateway_raw.partition("%")
    if sep:
        return CanonicalStaticRoute(
            destination=dest,
            gateway=gw,
            interface=egress,
            metric=metric,
            description=description,
        )
    if _names_an_interface(gateway_raw):
        # A bare interface name: a route out of that interface, with
        # no next hop -- the form the renderer writes for a route
        # that has an ``interface`` and no ``gateway``.  Kept in
        # ``gateway`` it was a next hop another vendor writes as an
        # address, and the port translator rewrote it only where
        # the tree had an interface of that name.
        return CanonicalStaticRoute(
            destination=dest,
            interface=gateway_raw,
            metric=metric,
            description=description,
        )
    return CanonicalStaticRoute(
        destination=dest,
        gateway=gateway_raw,
        metric=metric,
        description=description,
    )


def _names_an_interface(gateway: str) -> bool:
    """Whether a route's ``gateway=`` value is one interface's name.

    A route's gateway is an IP address or an interface, and an ECMP
    route has several (RouterOS manual, IP Routing), which the caller
    splits; ``<ip>%<interface>`` pins an address to an interface, and
    is split by the caller too.  One value that is not an address is
    an interface's name.
    """
    if not gateway:
        return False
    try:
        ipaddress.ip_address(gateway)
    except ValueError:
        return True
    return False


# ---------------------------------------------------------------------------
# Shared name/type helpers (re-imported by render.py)
# ---------------------------------------------------------------------------


def _is_ethernet_name(name: str) -> bool:
    """Does this name look like a MikroTik ethernet port?

    A guess at the KIND of interface, for its type and its place in
    the output: ``ether1_ADMIN`` is most likely a port.  It is not a
    factory name -- :func:`.port_names.is_factory_port_name` says
    which names are.
    """
    return bool(re.match(r"^ether\d", name, re.IGNORECASE))


#: The types a record of a port has: an interface the config only
#: refers to is typed by nothing.
_PORT_TYPES = frozenset({"", "ianaift:ethernetCsmacd"})


def _name_the_hardware(ifaces: Iterable[CanonicalInterface]) -> None:
    """Give a port the config names by its factory name that name as
    its ``default_name``.

    A port no line renames keeps the name the device gave it, and an
    export writes no ``/interface ethernet`` line for a port with
    nothing set on it: an SFP port known only from ``/ip address`` or a
    bonding's ``slaves=`` is still the hardware of that name.  Without
    it an entry that gives the port a name of its own was written ``set
    [ find name=<new> ]``, a lookup no device matches.

    Only a factory name (:func:`.port_names.is_factory_port_name`), and
    only on a record of a port, not a VLAN, bridge, bond or tunnel some
    line named so -- nor a sub-interface, which is typed as its port
    is (``add interface=ether1 name=ether5 vlan-id=5``).  A line that
    still uses a port's factory name after
    ``set [ find default-name=ether5 ] name=lan5`` -- what a
    hand-merged file has -- is given it too, as ``ether<N>`` always
    was: two records then look one port up, and the mapping onto a
    declared device refuses to pair them, since which of the two the
    port is cannot be told.
    """
    for iface in ifaces:
        if (
            not iface.default_name
            and iface.interface_type in _PORT_TYPES
            and iface.dot1q_vlan is None
            and is_factory_port_name(iface.name)
        ):
            iface.default_name = iface.name


def _is_vlan_name(name: str) -> bool:
    """Does this name look like a VLAN interface?"""
    return bool(re.match(r"^vlan\d", name, re.IGNORECASE))


# ---------------------------------------------------------------------------
# Cross-vendor name classifiers
# ---------------------------------------------------------------------------
#
# When a CanonicalIntent originates from a non-MikroTik codec the
# interface ``name`` is whatever the source vendor minted (``wan``,
# ``lan``, ``ge-0/0/0``, ``GigabitEthernet0/0/0``, ``Loopback0`` ...)
# and ``default_name`` is empty.  The render path needs a way to
# decide which interfaces belong inside which RouterOS section
# (``/interface vlan``, ``/interface bridge``, ``/interface bonding``,
# ``/interface ethernet``).  ``_is_vlan_name`` / ``_is_ethernet_name``
# above are MikroTik-shaped; the helpers below are intentionally
# permissive cross-vendor classifiers used as exclusion filters in
# the renderer.


def _looks_like_vlan_iface(name: str) -> bool:
    """Permissive: name looks like a VLAN/SVI interface from any vendor.

    Matches MikroTik ``vlanN`` form, generic ``vlan*`` names, and the
    Junos/IOS-style subinterface unit form (``ge-0/0/0.10``,
    ``Vlan100``, ``irb.0``).
    """
    if not name:
        return False
    if re.match(r"^vlan", name, re.IGNORECASE):
        return True
    # Subinterface unit form: anything with a dot followed by digits.
    # Junos `ge-0/0/0.10`, IOS `GigabitEthernet0/0/0.100`, etc.
    return bool(re.search(r"\.\d+$", name))


def _looks_like_bridge_iface(name: str) -> bool:
    """Permissive: name looks like a bridge interface from any vendor."""
    if not name:
        return False
    return bool(re.match(r"^(bridge|br\d)", name, re.IGNORECASE))


def _looks_like_lag_iface(name: str) -> bool:
    """Permissive: name looks like a LAG/port-channel interface.

    Covers MikroTik ``bondN``, Cisco ``Port-channelN`` /
    ``port-channelN`` / ``PoN``, ArubaOS-S ``trkN`` / ``TrkN``,
    and Junos aggregated ethernet ``aeN``.
    """
    if not name:
        return False
    return bool(
        re.match(r"^(bond\d|port-channel\d|po\d|trk\d|ae\d)",
                 name, re.IGNORECASE)
    )


def _infer_iface_type_from_name(name: str) -> str:
    """Map a RouterOS interface-name pattern to the canonical IANA
    interface-type string.

    Any code that materialises a fresh ``CanonicalInterface`` must use
    this — otherwise different sections populate ``interface_type``
    inconsistently and round-trips drift.  Order matters: more-specific
    patterns come first.
    """
    if _is_vlan_name(name):
        return "ianaift:l3ipvlan"
    if _is_ethernet_name(name):
        return "ianaift:ethernetCsmacd"
    if re.match(r"^bond\d", name, re.IGNORECASE):
        return "ianaift:ieee8023adLag"
    if re.match(r"^(br|bridge)\d", name, re.IGNORECASE):
        return "ianaift:bridge"
    if name == "lo":
        # The loopback RouterOS 7.14 and later has of its own: an
        # address is put on it with no ``add`` line for the interface.
        # (A bridge a config names ``lo`` is a bridge: the
        # ``/interface bridge`` handler types it.)
        return "ianaift:softwareLoopback"
    return ""


def _sort_interfaces(
    ifaces: Iterable[CanonicalInterface],
) -> list[CanonicalInterface]:
    """Deterministic interface ordering for reproducible output.

    Ethernet ports first (natural-sort by numeric suffix), then bridges,
    then VLAN interfaces, then everything else.
    """
    def sort_key(iface: CanonicalInterface) -> tuple[int, int, str]:
        name = iface.name
        if _is_ethernet_name(name):
            m = re.match(r"^ether(\d+)", name, re.IGNORECASE)
            return (0, int(m.group(1)) if m else 0, name)
        if name.startswith("bridge"):
            return (1, 0, name)
        if _is_vlan_name(name):
            m = re.match(r"^vlan(\d+)", name, re.IGNORECASE)
            return (2, int(m.group(1)) if m else 0, name)
        return (3, 0, name)
    return sorted(ifaces, key=sort_key)
