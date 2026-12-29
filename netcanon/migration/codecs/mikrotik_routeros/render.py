"""
MikroTik RouterOS renderer — canonical tree to ``/export`` CLI text.

Extracted from ``codec.py`` during the parse/render split per the
``codecs/README.md`` split-codec convention.  Public function
(consumed by ``codec.py::MikroTikRouterOSCodec.render()``):

* :func:`render_intent` — one-shot render: ``CanonicalIntent`` in,
  RouterOS ``/export``-style command stream out.

Emission order mirrors what ``/export`` itself puts on the wire so a
re-applied script matches device round-trips cleanly: ``/system
identity``, ``/interface ethernet`` (port tweaks), ``/interface bridge``,
``/interface bonding``, ``/interface vlan``, ``/interface vrrp`` (one
``add`` per group with ``interface=<parent> vrid=N priority
v3-protocol preemption-mode interval`` + ``authentication=ah|simple
password=...`` when set), ``/ip address`` (including the VIP rows
``add address=X interface=vrrp<N>`` that bind anycast/virtual IPs
back to their group's pseudo-interface), ``/ip dhcp-client`` (one
``add`` per interface that takes its address from a DHCP server),
``/ipv6 address`` (GAP-EVPN-3,
same VIP-row pattern for ``v3-protocol=ipv6`` groups), ``/ip route``
and ``/ipv6 route`` (a route of a VRF is a ``# review:`` line: the
output puts nothing in a VRF),
``/snmp`` (+ ``/snmp community`` for v1/v2c + SNMPv3 USM),
``/radius``, ``/ip pool`` + ``/ip dhcp-server`` + ``/ip dhcp-server
network``, ``/user``,
``/ip dns``, ``/system ntp client``.  Non-``vrrp`` modes (HSRP /
CARP / anycast) surface as ``# review:`` comments and skip.

A VLAN is an ``/interface vlan``, and its one label is the interface's
``comment=``: the interface's own description where it states one,
and otherwise the VLAN's label (``_vlan_labels.vlan_labels``: an
IOS-XE ``name``, an OPNsense ``<descr>``).  Where the interface has a
description of its own, the VLAN's label is written in a ``# review:``
line above it.

A loopback is an empty bridge, ``loopback<N>``, except ``lo``: the
loopback RouterOS 7.14 and later has of its own, which no line can add
(:func:`_is_system_lo`).  Its addresses are put on it as they are, and
what no line says of it (a description; that it is disabled) is said in
a ``# review:`` line and a warning (:func:`system_lo_notes`).

Shared name/type helpers (``_is_vlan_name`` and the like) live in
:mod:`.parse`, and which names are factory port names in
:mod:`.port_names`; both are imported here — the README's split-codec
guidance keeps those edges directional (parse → render is invalid;
render → parse for shared utilities is fine).
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any

from ..._bonds import bond_word
from ..._logins import format_login_hosts_comment, format_remote_login_comment
from ..._radius_secrets import (
    format_review_comment as format_radius_review_comment,
)
from ..._radius_secrets import (
    radius_secret_is_migratable,
    unwrap_native_secret,
)
from ..._roles import ADMIN, may_operate
from ..._said import review, review_line
from ..._user_secrets import (
    classify_hash,
    format_empty_hash_comment,
    format_review_comment,
    holds_no_secret,
    is_migratable,
)
from ..._usm_keys import (
    aes_key_fit,
    protocols_lacked,
    unstated_cipher,
    user_usm_is_migratable,
    user_usm_kind,
)
from ..._vlan_labels import vlan_labels
from ..._vrrp_keys import typed_key, why_not_written
from ...canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalLocalUser,
    CanonicalVRRPGroup,
)
from ...canonical.transforms import is_every_vlan, with_vlan_interfaces
from .._helpers import (
    ONE_TRAP_COMMUNITY_ROUTEROS,
    TRAP_ONLY_ROUTEROS,
    V3_NO_ACCESS,
    VRRP_VERSION_NOT_STATED,
    another_trap_community_said,
    anycast_said,
    inform_host_not_written,
    one_mtu_written,
    same_vendor_version,
    trap_only_community,
    tunnel_written_as_gre,
    v3_grant_stated,
    vlan_ids_by_name,
)
from ..base import RenderError
from .dhcp_pools import render_pools
from .parse import (
    _is_vlan_name,
    _looks_like_bridge_iface,
    _looks_like_lag_iface,
    _looks_like_vlan_iface,
)
from .port_names import is_factory_port_name
from .snmp_v3_traps import v3_trap_targets

# ---------------------------------------------------------------------------
# Render-only constants
# ---------------------------------------------------------------------------

#: Above a VLAN interface whose own description holds the one label
#: RouterOS has, the label the source gives the VLAN (the words after
#: ``# review:``).
_LABEL_NOT_WRITTEN_REVIEW = (
    "VLAN {vid} is called {label} in the source; RouterOS "
    "has one label for a VLAN interface, its comment, which holds the "
    "description the source gives the interface -- choose which to keep"
)


#: A static aggregate is ``balance-xor``, which MikroTik calls a static
#: LAG mode that "can work together with static Link Aggregation Group
#: (LAG) interfaces"; ``active-backup`` needs no aggregate on the peer
#: (:mod:`netcanon.migration._bonds`).  Keyed by mode and balancing:
#: each Linux bonding mode RouterOS has is one pair of the two.
_CANONICAL_MODE_TO_ROUTEROS_BONDING = {
    ("active", "hash"): "802.3ad",
    # RouterOS doesn't distinguish LACP passive.
    ("passive", "hash"): "802.3ad",
    ("static", "hash"): "balance-xor",
    ("static", "round-robin"): "balance-rr",
    ("static", "broadcast"): "broadcast",
    ("active-backup", "hash"): "active-backup",
    ("active-backup", "transmit-load-balance"): "balance-tlb",
    ("active-backup", "adaptive-load-balance"): "balance-alb",
}


def _routeros_group(user: CanonicalLocalUser, source_vendor: str) -> str:
    """The group RouterOS ships that *user* is written in.

    ``full`` for an administrator and ``read`` for any other account.
    ``write`` may change the configuration (MikroTik: every policy but
    ``ftp`` and ``policy``), so it is only for a user a RouterOS config
    has in it: another platform's level 10 gives no such right
    (:mod:`netcanon.migration._roles`, "A level between").  Up to 0.8.1
    an account of any platform from level 10 to 14 was put in ``write``.

    Args:
        user: A local user of the tree.
        source_vendor: The tree's ``source_vendor``.
    """
    if user.privilege_level >= ADMIN:
        return "full"
    if may_operate(user, source_vendor):
        return "write"
    return "read"


def _login_host(user: CanonicalLocalUser) -> list[str]:
    """``address=<network>`` for the one network *user* may log in from;
    empty for a user with no limit.

    The network is written without host bits, which RouterOS refuses
    under a network's mask.  A user of several networks is not written
    (``CodecBase.login_hosts_held``).

    Raises:
        RenderError: Where the entry is no network.  The user written
            without it could log in from hosts it could not.
    """
    if not user.allowed_from:
        return []
    (written,) = user.allowed_from
    try:
        network = ipaddress.ip_network(written, strict=False)
    except ValueError as exc:
        raise RenderError(
            "mikrotik_routeros: a local user's allowed_from holds an entry "
            "that is no network",
            yang_path="/local-users/user/allowed-from",
        ) from exc
    return [f"address={network}"]


# ---------------------------------------------------------------------------
# Top-level entry
# ---------------------------------------------------------------------------


def _ros_major(version: str) -> int | None:
    """RouterOS major version (6 or 7) from a captured ``source_version`` like
    ``6.48.1`` / ``7.18.2``.

    Returns ``None`` for an empty string, garbage, or a dot-less token — the
    v6 NTP dialect gate only fires on affirmative dotted major-version
    evidence, never on a guess.

    Regex-free (a plain split): ``source_version`` is parser-derived from
    config text, so a regex here trips CodeQL's polynomial-ReDoS check for
    no real benefit.
    """
    v = version or ""
    if "." not in v:
        return None
    head = v.split(".", 1)[0]
    return int(head) if head.isdigit() else None


def _route_gateway(route: Any) -> str:
    """The ``gateway=`` value of one route: ``<ip>%<iface>`` where both
    are set (the next hop pinned to an egress interface), else the one
    that is -- and none for the route that discards, which is written
    ``blackhole`` (up to 0.8.2, ``gateway=Null0``: an interface
    RouterOS does not have)."""
    if route.discards:
        return ""
    if route.gateway and route.interface:
        return f"{route.gateway}%{route.interface}"
    return route.gateway or route.interface or ""


def _route_lines(routes: list[Any], one_list: bool) -> list[tuple[Any, list[str]]]:
    """The routes of a section, each with the gateways its line writes.

    The tree holds one next hop a route, and several routes to one
    destination at one distance are an ECMP route.  RouterOS 7 writes
    ECMP so, a line a gateway ("Multiple equally preferred routes are
    grouped together automatically and are used for ECMP", MikroTik,
    How Packets Are Routed:
    https://help.mikrotik.com/docs/pages/viewpage.action?pageId=30146592).
    A RouterOS 6 config writes it as ONE route with a list of gateways,
    which is what the parser splits; so where *one_list* is set (a tree
    read from RouterOS 6, written back for it) the routes of one group
    -- one destination, distance and comment, in no VRF -- are one line
    again, at the place of the first, each gateway once.  What two
    separate routes of one distance do on RouterOS 6 is not
    established: the same page says "selection of active route is
    arbitrary" under a note that asks whether it is still valid, and
    only a user of MikroTik's forum says that RouterOS 6 makes ECMP of a
    list alone.  A gateway that holds a ``,`` is never joined: the list
    would be read back as more gateways.  Grouped by key, once each.
    """
    out: list[tuple[Any, list[str]]] = []
    groups: dict[tuple[str, int, str], tuple[list[str], set[str]]] = {}
    for route in routes:
        gateway = _route_gateway(route)
        if not one_list or route.vrf or not gateway or "," in gateway:
            out.append((route, [gateway] if gateway else []))
            continue
        key = (route.destination or "", route.metric or 0, route.description or "")
        held = groups.get(key)
        if held is None:
            gateways = [gateway]
            groups[key] = (gateways, {gateway})
            out.append((route, gateways))
        elif gateway not in held[1]:
            held[1].add(gateway)
            held[0].append(gateway)
    return out


def _all_ip_literals(servers: list[str]) -> bool:
    """True iff ``servers`` is non-empty and every entry is an IP literal.

    RouterOS 6's ``primary-ntp=``/``secondary-ntp=`` slots accept IP
    addresses only; a hostname NTP server must stay on the v7 ``servers=``
    form (or the v6 ``server-dns-names=`` key, which this renderer doesn't
    emit)."""
    if not servers:
        return False
    for s in servers:
        try:
            ipaddress.ip_address(s)
        except ValueError:
            return False
    return True


def _render_ntp_client(tree: Any) -> list[str]:
    """Render the ``/system ntp client`` block, dialect-aware.

    RouterOS 7 (the default, and every cross-vendor / unknown-version render)
    uses the inline ``set ... servers=A,B`` form.  When the tree was parsed
    from a RouterOS **6** device (same-vendor sanitize / mikrotik→mikrotik)
    and carries one or two IP-literal NTP servers, emit the RouterOS-6
    ``set ... primary-ntp=A [secondary-ntp=B]`` form instead — a 6.x device
    rejects the v7 ``servers=`` key outright.

    Every other case (cross-vendor source, unknown version, hostname servers,
    3+ servers) keeps today's v7 output byte-identically.  The parser unions
    both forms, so the round-trip is stable on either dialect.

    Idempotent across a double sanitize: ``render_intent`` now echoes a
    ``# by RouterOS <ver>`` export-header comment on a same-vendor render
    (review #61), which the parser reads back into ``source_version`` — so a
    second pass still sees major==6 and re-emits the v6 form.  The canonical
    tree (``ntp_servers``) is preserved regardless of dialect.
    """
    if not tree.ntp_servers:
        return []
    servers = tree.ntp_servers
    lines = ["/system ntp client"]
    if (
        tree.source_vendor == "mikrotik_routeros"
        and _ros_major(tree.source_version) == 6
        and 1 <= len(servers) <= 2
        and _all_ip_literals(servers)
    ):
        parts = ["set enabled=yes", f"primary-ntp={_quote_if_needed(servers[0])}"]
        if len(servers) == 2:
            parts.append(f"secondary-ntp={_quote_if_needed(servers[1])}")
        lines.append(" ".join(parts))
    else:
        lines.append(f"set enabled=yes servers={_quote_if_needed(','.join(servers))}")
    lines.append("")
    return lines


#: The ``remote-address`` of a tunnel written with no destination: the
#: line takes one, and the unspecified address is an obvious sentinel.
_PLACEHOLDER_END = "remote-address=0.0.0.0"


def _an_ipv4_end(value: str) -> bool:
    """Whether *value* is an IPv4 address, the end a tunnel's line
    is written with."""
    try:
        ipaddress.IPv4Address(value)
    except ValueError:
        return False
    return True


def _dhcp_client_section(tree: CanonicalIntent) -> list[str]:
    """The ``/ip dhcp-client`` section: an ``add`` for each interface
    that takes its IPv4 address from a DHCP server, or nothing.

    ``disabled=no`` is written out: a release before RouterOS 7 adds a
    client that is off (:class:`.parse._DHCPClients` has what says so).
    A client beside a static address is written as well: RouterOS keeps
    the two in menus of their own, and an interface can have both.  The
    client is for "any Ethernet-like interface" (MikroTik, "DHCP
    Client"), so one on a GRE or IPIP tunnel is a review line in place
    of its ``add``; an EoIP tunnel is an Ethernet-like interface.
    """
    lines = []
    for iface in tree.interfaces:
        if not iface.dhcp_client or _lo_held_down(iface):
            continue
        if _is_tunnel_type(iface) and (iface.tunnel_type or "").lower() != "eoip":
            lines.append("# review: " + review(
                "the source takes an address for this tunnel from a DHCP server; "
                "RouterOS has a DHCP client for an Ethernet-like interface only, "
                "so none is written",
                f"interface {iface.name}",
            ))
            continue
        lines.append(f"add disabled=no interface={_quote_if_needed(iface.name)}")
    return ["/ip dhcp-client", *lines, ""] if lines else []


def _tunnel_ends(iface: Any) -> tuple[list[str], list[str]]:
    """The ends of a tunnel's ``add`` line, and a review line for each
    end the line is written without.

    MikroTik's GRE, EoIP and IPIP pages type ``local-address`` and
    ``remote-address`` as an IP address, and every example there is an
    IPv4 one: this codec writes an IPv4 end.  A source that is an
    interface (the line takes an address), and an IPv6 end or a host
    name, are a review line each, and the tunnel is written without
    that end.  A tunnel written with no destination has the placeholder
    :data:`_PLACEHOLDER_END`.  Up to 0.8.2 no end was written.

    Args:
        iface: A tunnel interface of the tree.

    Returns:
        The ``key=value`` parts of the line, and the review lines to
        write before it.
    """
    parts: list[str] = []
    notes: list[str] = []
    where = f"interface {iface.name}"
    source = iface.tunnel_source_interface or iface.tunnel_source_address
    if source:
        if not iface.tunnel_source_interface and _an_ipv4_end(source):
            parts.append(f"local-address={source}")
        else:
            notes.append("# review: " + review(
                f"the tunnel's source is {source}, and this codec writes "
                f"an IPv4 local address only: the tunnel is written "
                f"without it",
                where,
            ))
    destination = iface.tunnel_destination
    if destination and _an_ipv4_end(destination):
        parts.append(f"remote-address={destination}")
    else:
        if destination:
            notes.append("# review: " + review(
                f"the tunnel's destination is {destination}, and this "
                f"codec writes an IPv4 remote address only: the tunnel is "
                f"written with the placeholder 0.0.0.0",
                where,
            ))
        parts.append(_PLACEHOLDER_END)
    return parts, notes


def render_intent(tree: Any) -> str:  # noqa: C901
    """Render a :class:`CanonicalIntent` to RouterOS ``/export`` text.

    Raises:
        RenderError: If *tree* is not a CanonicalIntent.
    """
    if not isinstance(tree, CanonicalIntent):
        raise RenderError(
            "mikrotik_routeros: tree must be a CanonicalIntent "
            "(legacy dict shapes are not supported by this codec).",
            yang_path="/",
        )

    # A VLAN's address is written on the VLAN's interface, a record of
    # its own.  Up to 0.8.2 a Junos VLAN whose routed interface is an
    # ``irb`` unit was written with no address.
    tree = with_vlan_interfaces(tree, "vlan{}".format)

    lines: list[str] = []

    # Echo the device's own RouterOS release as an export-header comment on a
    # same-vendor render (review #61 — brings MikroTik into #297's same-vendor
    # echo).  The parser reads it back into source_version (see _VERSION_RE), so
    # the v6 NTP dialect gate stays idempotent across a double sanitize instead
    # of decaying to the v7 form on pass 2 (when no header was emitted, pass 2
    # saw source_version == "").
    header_version = same_vendor_version(
        tree, vendor_id="mikrotik_routeros", default=""
    )
    if header_version:
        lines.append(f"# by RouterOS {header_version}")
        lines.append("")

    # ----- /system identity -----
    if tree.hostname:
        lines.append("/system identity")
        # Hostnames with spaces or special characters need
        # quoting — without quotes, a hostname like "Quinta Router"
        # renders as `set name=Quinta Router`, which RouterOS
        # parses as `name=Quinta` + an orphan token `Router`.
        # Surfaced by routeros-diff's verbose_export.rsc fixture.
        lines.append(f'set name={_quote_if_needed(tree.hostname)}')
        lines.append("")

    # ----- /system clock -----
    # A name of the tz database, which has no space and no quote in it
    # (:mod:`netcanon.migration._time_zones`).  Detection is turned off
    # beside it: with ``time-zone-autodetect`` on, the zone found from
    # the router's public address replaces a name set by hand after the
    # next startup.
    if tree.timezone:
        lines.append("/system clock")
        lines.append(
            "set time-zone-autodetect=no "
            f"time-zone-name={_quote_if_needed(tree.timezone)}"
        )
        lines.append("")

    # ----- /interface ethernet (tweaks to default ports) -----
    # Filter by exclusion rather than by MikroTik-shape match.
    # When the source intent comes from a non-MikroTik codec the
    # interface name is the source vendor's native name (`wan`,
    # `lan`, `ge-0/0/0`, `GigabitEthernet0/0/0`, `Loopback0`,
    # `irb`, ...) and `default_name` is empty.  The previous
    # `_is_ethernet_name` filter required `^ether\d`, so all of
    # those non-conforming names dropped out of the render and
    # their description/mtu/enabled/dhcp_client state never made
    # it onto the wire.  Surfaced as a top-rank Phase-4 finding
    # across the juniper_junos / opnsense / cisco_iosxe -> mikrotik
    # cross-vendor matrix.  Loopback / Tunnel emission still has
    # a gap (RouterOS expresses those as bridge / ovpn-server /
    # gre, not ethernet) but the broadened filter at least
    # carries the interface name forward instead of silently
    # dropping the whole row.  The /interface vlan, /interface
    # bridge and /interface bonding sections below own their
    # own ifaces so we exclude those by name shape.  A routed
    # sub-interface is a VLAN interface whatever its name: an entry
    # can give it one with no dot.
    ethernet_ifaces = [
        i for i in tree.interfaces
        if not _looks_like_vlan_iface(i.name)
        and i.dot1q_vlan is None
        and not _looks_like_bridge_iface(i.name)
        and not _looks_like_lag_iface(i.name)
        and i.interface_type != "ianaift:bridge"
        and i.interface_type != "ianaift:ieee8023adLag"
        and i.interface_type != "ianaift:l3ipvlan"
        and not _is_loopback_type(i)
        and not _is_tunnel_type(i)
    ]
    if ethernet_ifaces:
        lines.append("/interface ethernet")
        for iface in ethernet_ifaces:
            # Find clause: prefer the MikroTik factory ``default-name=``
            # form when we know the original factory port name - either
            # because parse captured it on a ``set [ find default-name=X ]``
            # line, or because the canonical name itself is one a
            # MikroTik device gives a port (``is_factory_port_name``:
            # ``ether1_ADMIN`` is not; in which case ``default-name``
            # is the right thing for the device to look up).  When
            # ``default_name`` is empty AND the name doesn't match the
            # factory shape - the common case for cross-vendor sources
            # whose interface names came from Junos / OPNsense / Cisco -
            # emit ``[ find name=X ]`` against the canonical name
            # instead.  Using ``default-name`` in that branch would
            # cause a round-trip to synthesise a spurious
            # ``default_name`` field on the second parse pass.
            use_default_name_form = bool(iface.default_name) or is_factory_port_name(
                iface.name
            )
            if use_default_name_form:
                find_key = iface.default_name or iface.name
                parts = [f"set [ find default-name={_quote_if_needed(find_key)} ]"]
                # Emit the renamed name only when it differs from
                # the factory default-name - avoids a noisy no-op
                # `name=ether1` on otherwise-default ports.
                if iface.name != find_key:
                    parts.append(
                        f"name={_quote_if_needed(iface.name)}"
                    )
            else:
                parts = [
                    f"set [ find name={_quote_if_needed(iface.name)} ]"
                ]
            if iface.description:
                parts.append(f'comment="{_escape(iface.description)}"')
            parts.append(f"disabled={_yes_no(not iface.enabled)}")
            # One MTU here: the IP MTU where the tree states no payload.
            mtu = one_mtu_written(iface)
            if mtu is not None:
                parts.append(f"mtu={mtu}")
            lines.append(" ".join(parts))
        lines.append("")

    # ----- /interface bridge -----
    # Emit any interface typed as a bridge.  Parsed state comes
    # from `_parse_interface_bridge`; without this render branch
    # the bridge survives parse but vanishes on render, which
    # breaks round-trip stability for any config using bridges
    # (surfaced by routeros-diff's verbose_export.rsc and the
    # taqavi provisioning script).
    bridge_ifaces = [
        i for i in tree.interfaces
        if i.interface_type == "ianaift:bridge"
    ]
    # RouterOS 6 has no loopback interface, and 7.14 and later has one
    # only, ``lo`` -- the documented idiom for a loopback is an empty
    # bridge with no slaves
    # (RouterOS community wiki at
    # https://wiki.mikrotik.com/wiki/Manual:Creating_IPv6_loopback_address
    # plus the RouterOS Bridging+Switching docs at
    # https://help.mikrotik.com/docs/spaces/ROS/pages/328068/Bridging+and+Switching).
    # Without an explicit declaration, a cross-vendor source that
    # carried a loopback (Cisco ``Loopback0``, Junos ``lo0``, Arista
    # ``Loopback1``) would get its loopback name dropped on render
    # AND have its IP synthesised as a stub via ``/ip address add
    # interface=lo0`` -- the device would create a phantom ``lo0``
    # ethernet interface with no factory backing.  Emitting the
    # bridge declaration up front means the ``/ip address`` row
    # binds to a real interface.  Phase 4b cisco_iosxe (NETCONF)
    # cross-vendor finding.
    #
    # Not ``lo``: RouterOS 7.14 and later has a loopback of its own by
    # that name, which a bridge cannot be added under
    # (:func:`_is_system_lo`).
    loopback_ifaces = [
        i for i in tree.interfaces
        if _is_loopback_type(i) and not _is_system_lo(i)
    ]
    # Each VLAN's id by its name, read once: a VLAN interface's tag is
    # asked of it for every one (``_vlan_id_for``).
    vlan_ids = vlan_ids_by_name(tree.vlans)
    # Cross-vendor sources (Cisco / Junos / OPNsense / FortiGate)
    # don't model an L2 software-bridge primitive the way RouterOS
    # does, so parse produces zero ``ianaift:bridge`` interfaces.
    # The /interface vlan block below normally pins every VLAN
    # child to ``interface=bridge1`` by convention — RouterOS
    # rejects a ``/interface vlan add interface=bridge1 ...``
    # line when ``bridge1`` doesn't exist yet.
    #
    # BUT: when the source already has a clear "VLAN parent" port
    # (OPNsense ``ixl0`` carrying all five VLANs, or a Cisco
    # router-on-stick with one trunk physical port), we should
    # bind the VLANs to that interface's target-side rename
    # instead of synthesising ``bridge1``.  The bridge-synth path
    # was added for the c9300-style switching topology where
    # there's no single L3 / trunk anchor, just many switchports.
    # Synthesising bridge1 unconditionally hides the source's
    # router-on-stick topology and routes the LAN IP and the
    # VLANs onto disjoint interfaces.
    #
    # Identification rule (kept deliberately narrow for the common
    # case): exactly ONE non-vlan / non-bridge / non-lag /
    # non-loopback interface that carries either an L3 IP or L2
    # trunk semantics.  When zero or many candidates exist, fall
    # back to bridge1.  See :func:`_identify_vlan_parent` for the
    # full logic.
    #
    # Same-vendor round-trips with real bridges (``downstream``,
    # ``upstream``, ``br-lan``) keep their parents — synthetic
    # bridge1 is added only where a VLAN is written on it, and
    # then always, also beside a bridge of the source's own: a
    # line that names a bridge the output does not have is
    # refused.  The round-trip stability guard in
    # ``tests/unit/migration/test_real_captures.py`` would catch
    # a phantom ``bridge1`` regression.  Surfaced by the c9300
    # smoke test (issue #4 in
    # ``tests/fixtures/real/user_smoke_findings.md``) and refined
    # by the OPNsense supergate smoke test (issue #7 same file).
    # RouterOS docs:
    # https://help.mikrotik.com/docs/spaces/ROS/pages/328068/VLAN
    # — ``interface=`` must reference an existing parent.
    #
    # A VLAN interface whose config states its parent
    # (``vlan_parent``, RouterOS ``interface=``) is written on that
    # parent, and nothing is chosen for it; nor for a routed
    # sub-interface, which rides on the port its name is a unit of
    # (below).  A parent is chosen only where some VLAN is rendered
    # without one of its own: a VLAN interface from a config whose
    # names say the parent, a sub-interface whose name gives no port,
    # or a VLAN with no interface.  Chosen for a VLAN whose parent was
    # stated, the single-anchor rule put every VLAN of a RouterOS
    # bridge on the one port that had an address or a trunk.
    vlan_ifaces = [
        i for i in tree.interfaces
        if i.interface_type == "ianaift:l3ipvlan"
        or i._of_vlan is not None
        or _is_vlan_name(i.name)
        or i.dot1q_vlan is not None
    ]
    on_a_stated_parent = {
        _vlan_id_for(i, vlan_ids)
        for i in vlan_ifaces if i.vlan_parent and i.dot1q_vlan is None
    }
    # The tags of what is written with no parent of its own.  ``None``,
    # an interface whose VLAN is not known, gets no line (below).
    with_no_parent = {
        i.dot1q_vlan if i.dot1q_vlan is not None else _vlan_id_for(i, vlan_ids)
        for i in vlan_ifaces
        if not (i.vlan_parent or (i.dot1q_vlan is not None and _port_of_unit(i.name)))
    }
    with_no_parent |= {vlan.id for vlan in tree.vlans} - on_a_stated_parent
    vlan_parent_iface = _identify_vlan_parent(tree) if with_no_parent else None
    # Asked for each VLAN: the port is the parent of those the config puts
    # on it, and the others go on ``bridge1``.
    carried = _vlans_carried_by(tree, vlan_parent_iface)

    def chosen_parent(vid: int | None) -> str:
        if vlan_parent_iface is not None and vid in carried:
            return vlan_parent_iface
        return "bridge1"

    needs_synthetic_bridge1 = any(
        vid is not None and chosen_parent(vid) == "bridge1" for vid in with_no_parent
    )
    emitted_bridge_names: set[str] = set()
    if bridge_ifaces or loopback_ifaces or needs_synthetic_bridge1:
        lines.append("/interface bridge")
        for iface in bridge_ifaces:
            parts = ["add"]
            if iface.description:
                parts.append(f'comment="{_escape(iface.description)}"')
            parts.append(f"name={_quote_if_needed(iface.name)}")
            if not iface.enabled:
                parts.append("disabled=yes")
            lines.append(" ".join(parts))
            emitted_bridge_names.add(iface.name)
        # Loopback interfaces — same /interface bridge section,
        # no slaves attached.  The default protocol-mode is fine
        # for an unattached bridge; we deliberately don't pin it
        # (matches the same-vendor round-trip baseline where
        # MikroTik /export also omits the default).  Comment
        # carries the canonical description through.
        for iface in loopback_ifaces:
            if iface.name in emitted_bridge_names:
                # Pathological case where an iface is typed both
                # bridge AND loopback — already emitted, skip.
                continue
            parts = ["add"]
            if iface.description:
                parts.append(f'comment="{_escape(iface.description)}"')
            parts.append(f"name={_quote_if_needed(iface.name)}")
            if not iface.enabled:
                parts.append("disabled=yes")
            lines.append(" ".join(parts))
            emitted_bridge_names.add(iface.name)
        # The synthetic add is idempotent — track which bridge
        # names have already been emitted so re-entry would not
        # double up.
        if needs_synthetic_bridge1 and "bridge1" not in emitted_bridge_names:
            lines.append("add name=bridge1")
            emitted_bridge_names.add("bridge1")
        lines.append("")
    # ``lo`` is written no line of its own, so what no line says of it
    # is said here, as it is in the job's warnings.
    lo_notes = system_lo_notes(tree)
    if lo_notes:
        lines.extend(review for review, _ in lo_notes)
        lines.append("")
    # ----- /interface bonding (Tier 2 LAGs) -----
    if tree.lags:
        # The bond's human-readable comment is carried on the synthetic
        # CanonicalInterface the parse path materialises (parse.py
        # ``_parse_interface_bonding``), not on CanonicalLAG itself — look
        # it up by name so a bond's ``comment=`` round-trips (it otherwise
        # silently dropped on this supported path).
        _lag_desc = {
            i.name: i.description for i in tree.interfaces if i.description
        }
        # And its admin state, on the same record: a LAG that is
        # shut is ``disabled=yes``, as a bridge or a VLAN is.  With
        # none, a shut LAG from any source came out up.
        _lag_shut = {i.name for i in tree.interfaces if not i.enabled}
        lines.append("/interface bonding")
        for lag in tree.lags:
            parts = ["add"]
            if lag.members:
                parts.append(f"slaves={_quote_if_needed(','.join(lag.members))}")
            parts.append(
                "mode=" + (bond_word(
                    _CANONICAL_MODE_TO_ROUTEROS_BONDING, lag.mode, lag.balancing,
                ) or "802.3ad")
            )
            parts.append(f"name={_quote_if_needed(lag.name)}")
            desc = _lag_desc.get(lag.name)
            if desc:
                parts.append(f'comment="{_escape(desc)}"')
            if lag.name in _lag_shut:
                parts.append("disabled=yes")
            lines.append(" ".join(parts))
        lines.append("")

    # ----- /interface <encap> (tunnel emission) -----
    # Cross-vendor sources (Cisco ``interface Tunnel0``, Junos
    # ``gr-0/0/0``, FortiGate ``gre1``) populate
    # ``interface_type='ianaift:tunnel'`` for tunnel interfaces.
    # Without a dedicated render branch the iface name only
    # surfaces as a target of ``/ip address add interface=<name>``
    # and RouterOS synthesises a phantom stub on the wire.
    # Emitting an explicit ``/interface gre add name=<name>``
    # declaration up front means the address binding is well-
    # formed.  RouterOS docs:
    # https://help.mikrotik.com/docs/spaces/ROS/pages/24805531/GRE
    # -- ``/interface gre add name=... remote-address=...
    # local-address=...``.
    #
    # The canonical :class:`CanonicalInterface` does NOT carry
    # tunnel endpoint addresses (no ``local_address`` /
    # ``remote_address`` fields in v1).  We therefore emit the
    # declaration with a placeholder ``remote-address=0.0.0.0``
    # and a review comment so the operator knows to populate the
    # real endpoint pair before deployment.
    #
    # The canonical ``tunnel_type`` discriminator (added in the
    # validation cleanup wave) selects between
    # ``/interface gre`` / ``/interface eoip`` / ``/interface
    # ipip``.  Empty / unrecognised values fall back to GRE
    # (the most common cross-vendor case — matches Cisco
    # ``Tunnel0`` default mode, Junos ``gr-`` / ``ip-`` interfaces,
    # FortiGate ``gre<N>``).  IPSEC / VXLAN values fall back to
    # GRE too because RouterOS exposes IPSEC and VXLAN through
    # different sections (``/ip ipsec policy``, ``/interface
    # vxlan``) that need the full canonical surface to be wired
    # — the GRE fallback at least preserves the iface name so
    # downstream ``/ip address`` bindings find a target.  Phase
    # 4b cisco_iosxe (NETCONF) cross-vendor finding.
    tunnel_ifaces = [
        i for i in tree.interfaces
        if _is_tunnel_type(i)
    ]
    if tunnel_ifaces:
        # Group by tunnel_type so each RouterOS section is emitted
        # exactly once.  The grouping order matches the canonical
        # interface order (stable per source codec).
        seen_kinds: list[str] = []
        ifaces_by_kind: dict[str, list[Any]] = {}
        for iface in tunnel_ifaces:
            kind = (iface.tunnel_type or "").lower()
            if kind not in ("gre", "eoip", "ipip"):
                kind = "gre"  # Fallback for "" / "ipsec" / "vxlan".
            if kind not in ifaces_by_kind:
                ifaces_by_kind[kind] = []
                seen_kinds.append(kind)
            ifaces_by_kind[kind].append(iface)
        for kind in seen_kinds:
            lines.append(f"/interface {kind}")
            for iface in ifaces_by_kind[kind]:
                ends, notes = _tunnel_ends(iface)
                # A tunnel the tree does not hold as GRE, written as
                # one by the fallback above, is said.
                stated = (iface.tunnel_type or "").lower()
                if stated != kind:
                    lines.append("# review: " + review(
                        tunnel_written_as_gre(stated, ""),
                        f"interface {iface.name}",
                    ))
                lines.extend(notes)
                parts = ["add"]
                # Carry source description; otherwise, where no
                # destination is written, a review note so operators
                # see the placeholder.
                if iface.description:
                    parts.append(f'comment="{_escape(iface.description)}"')
                elif _PLACEHOLDER_END in ends:
                    parts.append(
                        'comment="review: tunnel endpoint placeholder -- set local-address/remote-address"'
                    )
                parts.append(f"name={_quote_if_needed(iface.name)}")
                # GRE, EoIP and IPIP each take ``mtu`` (default auto);
                # the parser reads it back.  One MTU here: the IP MTU
                # where the tree states no payload.
                mtu = one_mtu_written(iface)
                if mtu is not None:
                    parts.append(f"mtu={mtu}")
                # The tunnel's ends (:func:`_tunnel_ends`): the
                # placeholder ``remote-address=0.0.0.0`` where no
                # destination is written.
                parts.extend(ends)
                # A tunnel that is shut is written so, as every other
                # section here writes one: the parser reads
                # ``disabled=`` on these lines, and an ``add`` without
                # it makes the tunnel enabled.  MikroTik's GRE and EoIP
                # pages list ``disabled (yes | no; Default: no)``; the
                # IPIP page lists no such row but prints the ``X -
                # disabled`` flag, so an IPIP item takes it too
                # (inferred).
                if not iface.enabled:
                    parts.append("disabled=yes")
                lines.append(" ".join(parts))
            lines.append("")

    # ----- /interface vlan -----
    # Filter by interface_type, not by name pattern.  Real configs
    # name VLAN interfaces freely (gn-mgmt, user-wifi, etc.); the
    # name-pattern filter used to require `vlan\d+` prefix which
    # silently dropped any non-conforming name on render.
    # Surfaced by routeros-diff's verbose_export.rsc (the
    # "gn-mgmt" VLAN interface named after its purpose, not its
    # ID).  ``vlan_ifaces`` is gathered above, where the parent is
    # chosen.
    #
    # A routed sub-interface (``dot1q_vlan``: IOS-XE ``encapsulation
    # dot1Q 10`` under ``Gi1/0/2.10``, Junos ``unit 10 vlan-id 10``) is
    # RouterOS's own VLAN interface on its port: ``add interface=ether2
    # name=ether2.10 vlan-id=10``.  Its tag is the tree's, not a VLAN
    # record's, and its port is the one its config states or the one
    # its name is a unit of (the translator sends a unit after its port
    # as ``<port>.<unit>``); a name that is no unit of a port (an entry
    # renamed it) rides on the parent chosen for every VLAN, under a
    # ``# review:`` line that says so.  Left out, the address was on an
    # interface the output did not define.  The tag is local to the
    # port, so it is not a VLAN of the switch: the VLANs below are
    # written whether or not a sub-interface has their id.
    #
    # A sub-interface of two 802.1Q tags (``dot1q_inner_vlan``) is a
    # VLAN interface on another: "In RouterOS, Q-in-Q can be
    # configured by adding one VLAN interface over another"
    # (MikroTik, "VLAN").  It is written, after every one of one tag,
    # on the sub-interface of its port with its outer tag, and where
    # the tree has none, on one made for it, ``<port>.<outer>``, under
    # a comment that says so.
    if vlan_ifaces or tree.vlans:
        lines.append("/interface vlan")
        rendered_vlan_ids: set[int] = set()
        labels = vlan_labels(tree)
        # The sub-interface of each port and outer tag, and every name
        # the output already has.
        outer_of: dict[tuple[str, int], str] = {}
        for iface in vlan_ifaces:
            port = iface.vlan_parent or _port_of_unit(iface.name)
            if port and iface.dot1q_vlan is not None and iface.dot1q_inner_vlan is None:
                outer_of.setdefault((port, iface.dot1q_vlan), iface.name)
        taken = {iface.name for iface in tree.interfaces}
        for iface in sorted(vlan_ifaces, key=lambda i: i.dot1q_inner_vlan is not None):
            if iface.dot1q_vlan is not None:
                vid = iface.dot1q_vlan
                port = iface.vlan_parent or _port_of_unit(iface.name)
                parent = port or chosen_parent(vid)
                if port is None:
                    lines.append("# review: " + review(
                        f"{iface.name} is a routed sub-interface (tag {vid}) "
                        f"whose name gives no port; it is written on "
                        f"{parent} -- move it to its port"
                    ))
                if iface.dot1q_inner_vlan is not None:
                    outer = outer_of.get((parent, vid))
                    if outer is None:
                        outer = _a_free_name(f"{parent}.{vid}", taken)
                        outer_of[(parent, vid)] = outer
                        lines.append(
                            f"# {outer}: the outer tag {vid} of "
                            f"{iface.name}, which has no interface of its "
                            f"own in the source"
                        )
                        lines.append(
                            f"add interface={_quote_if_needed(parent)} "
                            f"name={_quote_if_needed(outer)} vlan-id={vid}"
                        )
                    parent, vid = outer, iface.dot1q_inner_vlan
            else:
                vid = _vlan_id_for(iface, vlan_ids)
                parent = iface.vlan_parent or chosen_parent(vid)
            if vid is None:
                # No VLAN interface without an id.  Up to 0.8.2 nothing
                # said so, and an address was written on a name no line
                # defines.
                if iface.ipv4_addresses or iface.ipv6_addresses:
                    lines.append("# " + review_line(
                        f"interface {iface.name}",
                        "its VLAN is not known here, and RouterOS takes no "
                        "VLAN interface without a vlan-id; add it by hand",
                    ))
                continue
            # The interface's own description, and otherwise the
            # VLAN's label: RouterOS has one for the two.  A
            # sub-interface's tag is local to its port, so no VLAN of
            # the switch labels it.
            label = labels.get(vid, "") if iface.dot1q_vlan is None else ""
            comment = iface.description or (
                label if label != iface.name else ""
            )
            if iface.description and label and label != iface.description:
                lines.append("# review: " + review(
                    _LABEL_NOT_WRITTEN_REVIEW.format(vid=vid, label=label),
                    f"interface {iface.name}",
                ))
            parts = ["add"]
            if comment:
                parts.append(f'comment="{_escape(comment)}"')
            # Bind to the parent the config states, and otherwise
            # to the one chosen above -- either an identified
            # source-side parent's renamed target name
            # (router-on-stick: OPNsense ixl0 → sfp-sfpplus1) or
            # the synthesised ``bridge1`` (switching topology) -- or,
            # for a sub-interface, its own port.
            parts.append(f"interface={_quote_if_needed(parent)}")
            parts.append(f"name={_quote_if_needed(iface.name)}")
            parts.append(f"vlan-id={vid}")
            # ``mtu`` is the VLAN interface's layer-3 MTU (default
            # 1500), the parser reads it back.  One MTU here: the IP MTU
            # where the tree states no payload.  Left out, an AOS-CX
            # VLAN interface's ``ip mtu 9198`` was 1500 here.
            mtu = one_mtu_written(iface)
            if mtu is not None:
                parts.append(f"mtu={mtu}")
            # Admin-state: a shut VLAN SVI must carry disabled=yes, else
            # RouterOS defaults it up and the shutdown silently inverts on
            # reparse (the ethernet path above already emits this).
            if not iface.enabled:
                parts.append("disabled=yes")
            lines.append(" ".join(parts))
            if iface.dot1q_vlan is None:
                rendered_vlan_ids.add(vid)
        # VLANs defined in intent.vlans but without a matching
        # interface still get rendered so the id survives the
        # round-trip.  Dedupe by vlan-id (not name) so we don't
        # double-emit when an iface carrying vid=N is already out.
        for vlan in tree.vlans:
            if vlan.id in rendered_vlan_ids:
                continue
            synthetic_name = f"vlan{vlan.id}"
            parts = ["add"]
            label = labels.get(vlan.id, "")
            if label and label != synthetic_name:
                parts.append(f'comment="{_escape(label)}"')
            parts.append(f"interface={_quote_if_needed(chosen_parent(vlan.id))}")
            parts.append(f"name={synthetic_name}")
            parts.append(f"vlan-id={vlan.id}")
            lines.append(" ".join(parts))
            rendered_vlan_ids.add(vlan.id)
        lines.append("")

    # ----- /interface vrrp + VIP rows -----
    # Two-stage emit: the ``/interface vrrp`` section declares the
    # group (parent interface, vrid, priority, preempt, auth, etc.)
    # and a separate ``/ip address add address=X/Y interface=<vrrp-
    # pseudo-name>`` line attaches the virtual IP.  The VIP rows
    # accumulate alongside ``ip_rows`` / ``ip6_rows`` so the existing
    # ``/ip address`` / ``/ipv6 address`` sections cover them.
    # RouterOS grammar reference:
    # https://help.mikrotik.com/docs/spaces/ROS/pages/24805377/VRRP
    vrrp_lines, vrrp_v4_rows, vrrp_v6_rows = _render_vrrp(tree)

    # ----- /ip address -----
    ip_rows: list[tuple[str, int, str]] = []  # (ip, prefix, iface)
    for iface in tree.interfaces:
        if _lo_held_down(iface):
            continue
        for addr in iface.ipv4_addresses:
            ip_rows.append((addr.ip, addr.prefix_length, iface.name))
    ip_rows.extend(vrrp_v4_rows)
    if vrrp_lines:
        lines.append("/interface vrrp")
        lines.extend(vrrp_lines)
        lines.append("")
    if ip_rows:
        lines.append("/ip address")
        for ip, prefix, iface_name in ip_rows:
            lines.append(
                f"add address={_quote_if_needed(f'{ip}/{prefix}')} "
                f"interface={_quote_if_needed(iface_name)}"
            )
        # An address that is its own anycast gateway is written as this
        # router's own, so it is said (:func:`.._helpers.anycast_said`).
        lines.extend(
            f"# review: {said}"
            for iface in tree.interfaces
            if not _lo_held_down(iface)
            for said in anycast_said(iface.ipv4_addresses, f"interface {iface.name}")
        )
        lines.append("")

    # ----- /ip dhcp-client -----
    lines.extend(_dhcp_client_section(tree))

    # ----- /ipv6 address (GAP-EVPN-3) -----
    ip6_rows: list[tuple[str, int, str]] = []
    for iface in tree.interfaces:
        if _lo_held_down(iface):
            continue
        for v6 in iface.ipv6_addresses:
            ip6_rows.append((v6.ip, v6.prefix_length, iface.name))
    ip6_rows.extend(vrrp_v6_rows)
    if ip6_rows:
        lines.append("/ipv6 address")
        for ip, prefix, iface_name in ip6_rows:
            lines.append(
                f"add address={_quote_if_needed(f'{ip}/{prefix}')} "
                f"interface={_quote_if_needed(iface_name)}"
            )
        lines.extend(
            f"# review: {said}"
            for iface in tree.interfaces
            if not _lo_held_down(iface)
            for said in anycast_said(iface.ipv6_addresses, f"interface {iface.name}")
        )
        lines.append("")

    # ----- /ip route, /ipv6 route -----
    # RouterOS combines an IP next-hop and an outgoing interface
    # into a single ``gateway=`` argument using the
    # ``<ip>%<iface>`` form (the same shape the device displays
    # under ``immediate-gw=`` for resolved recursive routes).
    # See RouterOS Manual: IP/Route --
    # https://wiki.mikrotik.com/wiki/Manual:IP/Route -- and the
    # RouterOS Policy Routing reference at
    # https://help.mikrotik.com/docs/spaces/ROS/pages/59965508/Policy+Routing
    # which both document the ``gateway=<ip>%<iface>`` shape.
    #
    # The previous emit was an ``elif`` ladder which silently
    # dropped the interface field whenever both ``gateway`` and
    # ``interface`` were populated on the canonical record (e.g.
    # FortiGate ``set gateway 192.168.1.1`` + ``set device port1``
    # on the same static route).  Phase 4b fortigate_cli
    # cross-vendor finding.
    #
    # An IPv6 route is an ``add`` of ``/ipv6 route``: "To add or remove
    # routes /ip(ipv6) route menus should be used", ``/ip route``
    # listing the IPv4 routes and ``/ipv6 route`` the IPv6 ones
    # (MikroTik, IP Routing:
    # https://help.mikrotik.com/docs/spaces/ROS/pages/328084/IP+Routing).
    # Every route was an ``add`` of ``/ip route``, IPv6 ones included.
    # An ECMP route is a line a gateway, but for RouterOS 6, which is
    # written one list (:func:`_route_lines`).
    #
    # The route that discards is RouterOS 7's ``blackhole`` word
    # (``/ip route add dst-address=... blackhole``) and RouterOS 6's
    # ``type=blackhole``; ``unreachable`` and ``prohibit`` answer with
    # an ICMP error, which that route does not (MikroTik, IP Routing,
    # above, names the three types and the two ways to discard).
    ros6 = (
        tree.source_vendor == "mikrotik_routeros"
        and _ros_major(tree.source_version) == 6
    )
    one_list = ros6
    for head, routes in (
        ("/ip route", [r for r in tree.static_routes if ":" not in (r.destination or "")]),
        ("/ipv6 route", [r for r in tree.static_routes if ":" in (r.destination or "")]),
    ):
        if not routes:
            continue
        lines.append(head)
        for route, gateways in _route_lines(routes, one_list):
            if route.vrf:
                # The output makes no VRF or routing table, so a
                # route of one is left out and said.  Written as an
                # ``add``, it was a route of the main table, routing
                # traffic the source routed in another.
                lines.append("# review: " + review(
                    f"static route {route.destination} is in VRF "
                    f"{route.vrf}, and the output puts nothing in a VRF; "
                    f"not written"
                ))
                continue
            parts = ["add"]
            if route.description:
                parts.append(f'comment="{_escape(route.description)}"')
            parts.append(f"dst-address={_quote_if_needed(route.destination)}")
            # The whole ``gateway=`` value is one string, quoted as
            # one: an interface named with a space is part of it.
            if gateways:
                parts.append(f"gateway={_quote_if_needed(','.join(gateways))}")
            if route.discards:
                parts.append("type=blackhole" if ros6 else "blackhole")
            if route.metric:
                # RouterOS admin distance (default 1); emit only when the
                # canonical metric is set so ordinary routes stay clean.
                parts.append(f"distance={route.metric}")
            lines.append(" ".join(parts))
        lines.append("")

    # ----- /snmp (Tier 2) -----
    if tree.snmp is not None and (
        tree.snmp.communities or tree.snmp.location
        or tree.snmp.contact or tree.snmp.trap_hosts
        or tree.snmp.v3_users
    ):
        # RouterOS sends every trap host ONE community, the record
        # ``trap-community`` names (MikroTik, SNMP).  It is the
        # community of the first host, where that is one of the tree's
        # communities, else the tree's first; a host sent another is a
        # review line.  And a record answers queries, so a host whose
        # community is none of the tree's is a review line as well
        # (`trap_only_community`).  The tree's first community is the
        # default record, renamed, which is what RouterOS sends by
        # default; any other is named after the record is made.
        # A host sent SNMPv3 notifications is a trap target only where
        # every one is: they are all sent v1 / v2c traps, or all v3
        # (``trap-version``), as one record.  Such hosts are written
        # after the records are made (:mod:`.snmp_v3_traps`).
        # RouterOS sends a trap target traps, and has no inform
        # (`inform_host_why`): a host sent informs is a review line.
        sent = ""
        informs = [
            inform_host_not_written(
                "#", f"/snmp trap-target {host.address}", "RouterOS",
            )
            for host in tree.snmp.trap_hosts if host.notification == "inform"
        ]
        v2c_hosts = [
            host for host in tree.snmp.trap_hosts
            if not host.v3_user and host.notification != "inform"
        ]
        v3_hosts = [host for host in tree.snmp.trap_hosts if host.v3_user]
        if v2c_hosts:
            sent = tree.snmp.community_of(v2c_hosts[0])
            if sent and not tree.snmp.is_a_read_community(sent):
                sent = tree.snmp.trap_community
        targets: list[str] = []
        held: list[str] = list(informs)
        for host in v2c_hosts:
            community = tree.snmp.community_of(host)
            if community == sent or not community:
                targets.append(host.address)
            elif not tree.snmp.is_a_read_community(community):
                held.append(trap_only_community(
                    "#", f"/snmp trap-target {host.address}",
                    TRAP_ONLY_ROUTEROS,
                ))
            else:
                held.append("# " + another_trap_community_said(
                    f"/snmp trap-target {host.address}",
                    ONE_TRAP_COMMUNITY_ROUTEROS,
                ))
        lines.extend(held)
        lines.append("/snmp")
        parts = ["set", "enabled=yes"]
        if tree.snmp.contact:
            parts.append(f'contact="{_escape(tree.snmp.contact)}"')
        if tree.snmp.location:
            parts.append(f'location="{_escape(tree.snmp.location)}"')
        if targets:
            parts.append(
                f'trap-target={_quote_if_needed(",".join(targets))}'
            )
        lines.append(" ".join(parts))
        lines.append("")
        # Each user written as a record, with the record's level: what
        # a v3 trap host may be sent as.
        written: dict[str, str] = {}
        lines.append("/snmp community")
        # Whether a community of this output has the default record.
        taken_over = False
        if tree.snmp.communities or tree.snmp.v3_users:
            # The first community is the router's default one, renamed;
            # each other is added.  A community does not write unless
            # ``write-access=yes``, and answers only the network its
            # ``addresses`` names (MikroTik, SNMP).  A community whose
            # list is not one network never reaches here: the boundary
            # every render crosses leaves it out
            # (`writes_snmp_clients_of`, `netcanon.migration._snmp_clients`).
            for c in tree.snmp.communities:
                command = "add" if taken_over else "set [ find default=yes ]"
                write = " write-access=yes" if c.read_write else ""
                only = (
                    f" addresses={_quote_if_needed(c.clients[0])}"
                    if c.clients is not None and len(c.clients) == 1 else ""
                )
                lines.append(
                    f"{command} name={_quote_if_needed(c.community)}{write}{only}"
                )
                taken_over = True
            for u in tree.snmp.v3_users:
                # ⚠️ `authentication-password=` takes the operator's
                # PASSPHRASE -- RouterOS derives the localised USM key from it.
                # A value that is ALREADY a key run through that derivation a
                # second time yields a user that commits cleanly and
                # authenticates nobody.  The review comment carries no
                # `key=value` token, so `_parse_snmp_community` skips it.
                # Policy: :mod:`netcanon.migration._usm_keys`.
                if refuses_snmpv3_user(u, tree.source_vendor):
                    kind = user_usm_kind(u, tree.source_vendor)
                    lines.append(
                        f"# snmpv3 user {u.name} -- review: a {kind} USM key "
                        f"belongs to the source agent, so RouterOS cannot "
                        f"re-derive it; re-create this user and re-key it on "
                        f"the target"
                    )
                    continue
                # A privacy key that names no cipher is said in place of
                # the user: written with another cipher, or with none, it
                # is not the user the source holds.
                said = unstated_cipher(u, tree.source_vendor, "mikrotik_routeros")
                if said:
                    lines.append("# " + said)
                    continue
                # A protocol RouterOS has no value for is not written as
                # another: a user keyed with another hash authenticates
                # no manager, and one encrypted with another cipher is
                # not the user the source holds.
                lacked = snmpv3_protocols_lacked(u)
                if lacked:
                    lines.append("# " + review_line(
                        f"snmpv3 user {u.name}",
                        f"RouterOS has no {' and no '.join(lacked)}, and a "
                        f"user written with another would not match its "
                        f"manager; re-create this user on the target",
                    ))
                    continue
                # AES-256 with a hash too short for the key: how RouterOS
                # extends it is not established, so a source that names
                # its method is written with a line that asks for a check.
                fit = aes_key_fit(u, tree.source_vendor, "mikrotik_routeros", "RouterOS")
                if fit.refused:
                    lines.append("# " + fit.refused)
                    continue
                if fit.doubted:
                    lines.append("# " + fit.doubted)
                add_parts = ["add", f"name={_quote_if_needed(u.name)}"]
                # The level is what makes the record a v3 user: with
                # none it is ``security=none``, whose name alone grants
                # access over v1 and v2c, and an authenticated user
                # came out as a community anyone could use by its name
                # (MikroTik, SNMP).  A user with no authentication has
                # no v3-only record here, and the line says so (it
                # carries no ``key=value``, so the parser skips it).
                if u.auth_protocol:
                    add_parts.append(
                        "security=private" if u.priv_protocol
                        else "security=authorized"
                    )
                else:
                    # Through review_line, so that the job says it too:
                    # written as a plain f-string, it was a line no
                    # warning restated, in a job that said ``completed``.
                    lines.append("# " + review_line(
                        f"snmpv3 user {u.name}",
                        "a user with no authentication is written as "
                        "security none, and RouterOS answers v1 and v2c "
                        "requests by its name too",
                    ))
                if u.auth_protocol:
                    add_parts.append(
                        f"authentication-protocol="
                        f"{_SNMPV3_AUTH[u.auth_protocol.lower()]}"
                    )
                    if u.auth_passphrase:
                        add_parts.append(
                            f'authentication-password='
                            f'"{_escape(u.auth_passphrase)}"'
                        )
                if u.priv_protocol:
                    add_parts.append(
                        f"encryption-protocol="
                        f"{_SNMPV3_PRIV[fit.protocol]}"
                    )
                    if u.priv_passphrase:
                        add_parts.append(
                            f'encryption-password='
                            f'"{_escape(u.priv_passphrase)}"'
                        )
                # What the source's group grants the user.  RouterOS has
                # no group and no view: an entry reads every object
                # (``read-access``, ``yes`` by default) and writes where
                # it says ``write-access=yes`` (MikroTik, SNMP).  A group
                # of every object is written as that.  A user whose grant
                # the tree does not state would read every object here,
                # which its group on the source may not grant, so a line
                # says so -- except between two RouterOS configs, whose
                # parser states no grant.
                if u.group_access == "read-write":
                    add_parts.append("write-access=yes")
                elif (
                    not v3_grant_stated(u) and u.auth_protocol
                    and tree.source_vendor != "mikrotik_routeros"
                ):
                    lines.append("# " + review_line(
                        f"snmpv3 user {u.name}",
                        (
                            "the source's group grants it no access"
                            if u.group_access == V3_NO_ACCESS else
                            "the source states no grant of its group that "
                            "the tree can carry"
                        )
                        + ", and RouterOS lets this user read every "
                        "object; check what it may read",
                    ))
                lines.append(" ".join(add_parts))
                if u.auth_protocol:
                    written[u.name] = "priv" if u.priv_protocol else "auth"
        if not taken_over:
            lines.extend(_built_in_community_off(targets))
        lines.append("")
        # The record the trap hosts are sent, named once it is made
        # (it is one of the communities added above).
        if sent and sent != tree.snmp.trap_community:
            lines.append("/snmp")
            lines.append(f"set trap-community={_quote_if_needed(sent)}")
            lines.append("")
        # The hosts sent SNMPv3 notifications, as the record of their
        # user made above, or said.
        if v3_hosts:
            user, addresses, said = v3_trap_targets(
                v3_hosts, bool(v2c_hosts), written,
            )
            lines.extend(said)
            if addresses:
                lines.append("/snmp")
                lines.append(
                    f"set trap-community={_quote_if_needed(user)} "
                    f'trap-target={_quote_if_needed(",".join(addresses))} '
                    f"trap-version=3"
                )
                lines.append("")

    # ----- /radius (Tier 2 RADIUS) -----
    if tree.radius_servers:
        lines.append("/radius")
        for server in tree.radius_servers:
            parts = ["add", f"address={_quote_if_needed(server.host)}"]
            # (#482) See netcanon/migration/_radius_secrets.py — RouterOS
            # reads `secret=` as the literal shared secret.
            refused_secret = False
            if server.key:
                if radius_secret_is_migratable(
                    server.key, tree.source_vendor, "mikrotik_routeros",
                ):
                    parts.append(
                        f"secret={_quote_if_needed(unwrap_native_secret(server.key))}"
                    )
                else:
                    refused_secret = True
            if server.auth_port and server.auth_port != 1812:
                parts.append(f"authentication-port={server.auth_port}")
            if server.acct_port and server.acct_port != 1813:
                parts.append(f"accounting-port={server.acct_port}")
            # `service=login` is the default/safe value for a
            # RADIUS server record when nothing more specific
            # is known.  Real configs often use comma-separated
            # `login,ppp,hotspot,wireless,dhcp` — we preserve
            # only the baseline here.
            parts.append("service=login")
            lines.append(" ".join(parts))
            if refused_secret:
                lines.append(
                    format_radius_review_comment(
                        server.host,
                        comment_syntax="hash",
                        target_label="MikroTik RouterOS",
                        secret=server.key,
                    )
                )
        lines.append("")

    # ----- /ip pool + /ip dhcp-server + /ip dhcp-server network -----
    # RouterOS splits DHCP across /ip pool (the address range),
    # /ip dhcp-server (the server on its interface, with its lease)
    # and /ip dhcp-server network (network-scoped options); a pool that
    # states no whole range is written with what it hands out
    # (:mod:`.dhcp_pools`).
    lines.extend(render_pools(tree.dhcp_servers, tree.interfaces, _quote_if_needed)[0])

    # ----- /user (Tier 2 local users) -----
    if tree.local_users:
        lines.append("/user")
        for user in tree.local_users:
            # A user the source gives no password is a review line: one
            # added with none has a blank one ("If not specified, it is
            # left blank").  A RouterOS export holds no password, so
            # every user of one is here.
            if user.remote_login is not None:
                lines.append(format_remote_login_comment(
                    user, "hash", "RouterOS",
                ))
                continue
            if holds_no_secret(user.hashed_password):
                lines.append(format_empty_hash_comment(
                    user.name, comment_syntax="hash",
                    target_label="RouterOS",
                ))
                continue
            group = _routeros_group(user, tree.source_vendor)
            # Password emit gating: RouterOS only accepts plaintext
            # (``mikrotik_routeros`` -> {plaintext} in the central
            # ``_user_secrets._TARGET_ACCEPTS`` policy).  Foreign
            # hashes (bcrypt from OPNsense, type-9 from Cisco, $6$
            # from Arista, FortiOS ENC blobs) are NOT migratable —
            # RouterOS re-hashes the supplied value internally and
            # leaking the hash literal as a "password" would set
            # the user's password to the literal hash string, an
            # auth bypass for anyone who has read access to the
            # original config.  When the canonical carries a
            # plaintext password, emit it; when foreign-hashed,
            # emit a ``# user … -- review:`` comment IN
            # PLACE of the ``add`` line, so the operator has a
            # deterministic signal that a hash existed and the user
            # must be re-created.  Surfaced by OPNsense supergate
            # smoke test (issues #13 + #18 in
            # ``tests/fixtures/real/user_smoke_findings.md``).
            # ⚠️ The ``add`` line used to stay, without its password:
            # "If not specified, it is left blank" (RouterOS ``/user``
            # reference), so a ``group=full`` user with an EMPTY
            # password.  Refusing a secret drops the whole account.
            parts = [f"group={group}", f"name={_quote_if_needed(user.name)}"]
            if user.hashed_password and is_migratable(
                user.hashed_password, "mikrotik_routeros",
            ):
                _alg, payload = classify_hash(user.hashed_password)
                if payload:
                    parts.append(
                        f"password={_quote_if_needed(payload)}"
                    )
            elif user.hashed_password:
                # Unmigratable foreign hash — emit review comment
                # just above this user's add line.  Interleaved
                # shape (rather than block-first) keeps each
                # comment visually adjacent to its user, mirroring
                # the FortiGate / Cisco-IOSXE per-user pattern.
                algorithm, _payload = classify_hash(
                    user.hashed_password,
                )
                lines.append(
                    format_review_comment(
                        user.name,
                        algorithm,
                        comment_syntax="hash",
                        target_label="RouterOS",
                    )
                )
                continue
            if len(user.allowed_from) > 1:
                # MikroTik documents one network for a user.  One of
                # several, or a wider one that holds them all, is not the
                # source's limit, and none is no limit.
                lines.append(format_login_hosts_comment(
                    user, 1, "hash", "RouterOS",
                ))
                continue
            # ``disabled=yes``: an account of a RouterOS config that is
            # held so (the codec's ``writes_disabled_user``).
            held = ["disabled=yes"] if user.disabled else []
            lines.append(" ".join(["add", *_login_host(user), *held, *parts]))
        lines.append("")

    # ----- /ip dns (RouterOS has no /system dns) -----
    if tree.dns_servers:
        lines.append("/ip dns")
        lines.append(f"set servers={_quote_if_needed(','.join(tree.dns_servers))}")
        lines.append("")

    # ----- /system ntp client (dialect-aware: v6 vs v7) -----
    lines.extend(_render_ntp_client(tree))

    # Trim trailing blanks, leave exactly one newline at EOF.
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Render helpers
# ---------------------------------------------------------------------------


def _identify_vlan_parent(tree: CanonicalIntent) -> str | None:
    """Find the single canonical interface that should anchor VLAN
    children, or return None when no clear anchor exists.  It is asked
    for each VLAN whether the port carries it (:func:`_vlans_carried_by`): the
    port is the parent of those alone.

    Rationale: when the source config is a router-on-stick (single
    physical / LAG port carrying the LAN IP and all VLAN tags),
    the MikroTik render should bind the VLAN children to
    that port's renamed target name and skip the ``bridge1`` synth.
    (A VLAN interface whose config states its parent, as OPNsense's
    ``ixl0`` with VLAN 10/11/20/100/150, is written on that one
    and does not ask here.)
    When the source is a many-port switching topology (Cisco c9300
    with 24 trunk ports) there's no single anchor and we fall back
    to bridge1.

    The "single anchor" is identified by:

      1. Excluding VLAN-shape, bridge-shape, LAG-shape and loopback
         interfaces, and routed sub-interfaces (those have their own
         sections).
      2. From the rest, picking interfaces that look like an L3
         port (non-empty ``ipv4_addresses`` / ``ipv6_addresses``)
         OR an L2 trunk (non-empty ``trunk_allowed_vlans``).  A
         trunk that NAMES its VLANs is looked for before a trunk of
         EVERY VLAN: one of those is a candidate only when no trunk
         names a VLAN.  (A trunk that states no allowed list is a
         trunk of every VLAN on four platforms.  Counted beside the
         one port that lists the VLANs, a vPC peer link makes two
         candidates of a switch that has one anchor.)
      3. Returning the unique candidate's ``name`` if and only if
         exactly ONE candidate exists.  A port that has an address
         and names no VLAN is the parent of none, for it carries
         none: it is the one routed port of a switch (an uplink, a
         management port), and the VLANs written on it were tagged
         on a wire the source sends no tag on.  They go on
         ``bridge1``, as with several candidates.

    The narrow "exactly one" rule avoids over-engineering for the
    multi-parent case (some VLANs on port A, some on port B) —
    falling back to bridge1 is wrong-but-deployable in that
    rare case, while picking an arbitrary candidate would be
    silently wrong.  The OPNsense supergate fixture is the
    motivating single-parent case (see issue #7 in
    ``tests/fixtures/real/user_smoke_findings.md``).

    Note: this runs AFTER ``translate_port_names`` has rewritten
    the interface names, so the returned value is already in the
    target codec's naming convention.  No further renaming
    required at the call site.
    """
    candidates: list[str] = []
    # Trunks of every VLAN that have no address: candidates only if
    # no trunk names a VLAN.
    of_every_vlan: list[str] = []
    a_trunk_names_a_vlan = False
    for iface in tree.interfaces:
        # A routed sub-interface is a VLAN interface, whatever its name.
        if _looks_like_vlan_iface(iface.name) or iface.dot1q_vlan is not None:
            continue
        if _looks_like_bridge_iface(iface.name):
            continue
        if _looks_like_lag_iface(iface.name):
            continue
        if iface.interface_type in (
            "ianaift:bridge",
            "ianaift:ieee8023adLag",
            "ianaift:l3ipvlan",
            "ianaift:softwareLoopback",
            "softwareLoopback",
        ):
            continue
        # Loopback name shape (lo, loN, loopbackN) — the canonical
        # interface_type isn't always populated, so guard by name
        # too.  Mirrors the loopback branch in port_names.classify.
        if re.match(r"^(lo|loopback)\d*$", iface.name, re.IGNORECASE):
            continue
        has_l3 = bool(iface.ipv4_addresses) or bool(iface.ipv6_addresses)
        has_trunk = bool(iface.trunk_allowed_vlans)
        every = has_trunk and is_every_vlan(iface.trunk_allowed_vlans)
        if has_trunk and not every:
            a_trunk_names_a_vlan = True
        if every and not has_l3:
            of_every_vlan.append(iface.name)
        elif has_l3 or has_trunk:
            candidates.append(iface.name)
    if not a_trunk_names_a_vlan:
        candidates.extend(of_every_vlan)
    if len(candidates) != 1:
        return None
    return candidates[0]


def _vlans_carried_by(tree: CanonicalIntent, port: str | None) -> set[int]:
    """The VLANs of the switch that *port* carries, none for no port: its
    trunk list, without a tag the output has on the port already.

    That is the tag of a routed sub-interface, which is local to its port
    and no VLAN of the switch, or of a VLAN interface that states the port
    as its parent.  RouterOS takes one VLAN interface of a tag on a port
    ("each with a unique VLAN ID, per interface", MikroTik, "VLAN")."""
    carried: set[int] = set()
    if port is None:
        return carried
    ids = vlan_ids_by_name(tree.vlans)
    taken: set[int | None] = set()
    for iface in tree.interfaces:
        if iface.name == port:
            carried.update(iface.trunk_allowed_vlans)
        elif iface.dot1q_vlan is not None:
            if port == (iface.vlan_parent or _port_of_unit(iface.name)):
                taken.add(iface.dot1q_vlan)
        elif iface.vlan_parent == port:
            taken.add(_vlan_id_for(iface, ids))
    return carried - taken


#: Canonical interface_type values that mean "this is a loopback".
#: ``ianaift:softwareLoopback`` is the IANA-IF-MIB type (the
#: canonical form per :class:`CanonicalInterface`).  The bare
#: ``softwareLoopback`` form is accepted for parity with codecs
#: that normalise without the prefix.
_LOOPBACK_TYPES = frozenset(
    {"ianaift:softwareLoopback", "softwareLoopback"}
)

#: Canonical interface_type values that mean "this is a tunnel".
#: ``ianaift:tunnel`` is the IANA-IF-MIB type used by FortiGate /
#: Cisco / Junos parsers when classifying ``Tunnel<N>`` /
#: ``gre<N>`` / ``ssl.root`` interfaces.
_TUNNEL_TYPES = frozenset(
    {"ianaift:tunnel", "tunnel"}
)

#: Loopback name shape recognised regardless of ``interface_type``.
#: Mirrors the loopback branch in :mod:`.port_names` and the regex
#: used in :func:`_identify_vlan_parent` -- keeps the two
#: classification points aligned.
_LOOPBACK_NAME_RE = re.compile(r"^(lo|loopback)\d*$", re.IGNORECASE)


def _is_loopback_type(iface: Any) -> bool:
    """Return True if ``iface`` is a loopback by canonical type or
    by name shape.

    The ``interface_type`` check covers cross-vendor sources that
    populate the IANA-IF-MIB type (FortiGate, Junos).  The name-
    shape fallback covers sources that leave the type empty but
    use the canonical loopback naming (Cisco IOS-XE NETCONF,
    Arista EOS), so a renamed ``Loopback0`` -> ``lo0`` still gets
    the right declaration on the wire.
    """
    if iface.interface_type in _LOOPBACK_TYPES:
        return True
    return bool(_LOOPBACK_NAME_RE.match(iface.name))


def _is_system_lo(iface: Any) -> bool:
    """Return True for ``lo``, the loopback RouterOS 7.14 and later has
    of its own (7.14beta: "system - expose "lo" interface").

    It cannot be added or removed, and no other interface can take its
    name, so it is written no ``/interface bridge`` line: an address is
    put on it as it stands.  RouterOS 6 shows no ``lo``, and the port
    translator writes any other loopback ``loopback<N>``
    (:func:`.port_names.format_port_identity`), so only a ``lo`` of a
    RouterOS config, or one an operator's entry names, reaches here.  A
    bridge a config names ``lo`` is a bridge, and is written as one.
    """
    return iface.name == "lo" and iface.interface_type != "ianaift:bridge"


def _lo_held_down(iface: Any) -> bool:
    """Return True for a ``lo`` the source holds disabled: no line
    disables RouterOS's own, so its addresses are left out rather than
    put into service (:func:`system_lo_notes` says so)."""
    return _is_system_lo(iface) and not iface.enabled


def system_lo_notes(tree: Any) -> list[tuple[str, str]]:
    """What the output cannot say of ``lo`` (:func:`_is_system_lo`), as
    pairs of a ``# review:`` line and the job's warning for it.

    ``lo`` is written no line of its own, so its description is not
    written, and a ``lo`` the source holds disabled cannot be disabled:
    its addresses are left out.

    Returns:
        One pair for a description, and one for a disabled ``lo``.
    """
    notes: list[tuple[str, str]] = []
    for iface in getattr(tree, "interfaces", None) or []:
        if not _is_system_lo(iface):
            continue
        if iface.description:
            notes.append((
                "# review: lo is the loopback RouterOS 7.14 and later has "
                "of its own, and is written no line; its description in "
                "the source is not written",
                "lo is the loopback RouterOS 7.14 and later has of its "
                "own, and is written no line, so its description in the "
                "source is not written; a review line in the output says so.",
            ))
        if not iface.enabled:
            held = bool(iface.ipv4_addresses or iface.ipv6_addresses)
            left_out = "; its addresses are left out" if held else ""
            notes.append((
                "# review: lo is disabled in the source, and no line "
                "disables the loopback RouterOS 7.14 and later has of its "
                f"own{left_out}",
                "lo is disabled in the source, and no line disables the "
                f"loopback RouterOS 7.14 and later has of its own{left_out}; "
                "a review line in the output says so.",
            ))
    return notes


def _is_tunnel_type(iface: Any) -> bool:
    """Return True if ``iface.interface_type`` indicates a tunnel.

    No name-shape fallback here -- tunnel naming is more vendor-
    specific (``Tunnel0``, ``gre1``, ``gr-0/0/0``, ``ssl.root``)
    and conflating one of those shapes with a loopback or
    ethernet would be silently wrong.  Codecs that emit tunnels
    MUST populate :attr:`CanonicalInterface.interface_type`.
    """
    return iface.interface_type in _TUNNEL_TYPES


#: What a value may hold and be written as it stands: the characters
#: a RouterOS export itself leaves unquoted in a value -- letters,
#: digits and ``- . _ / : , %`` (names, addresses, prefixes, lists,
#: ``<gateway>%<interface>``).  Anything else is written as a string,
#: since outside one RouterOS reads it as script: white space parts two
#: words, ``;`` ends the command, ``$`` substitutes a variable, ``[ ]``,
#: ``( )`` and ``{ }`` open a command, an expression and a scope, ``#``
#: a comment, and a backslash is refused.  (MikroTik, "Scripting":
#: https://help.mikrotik.com/docs/spaces/ROS/pages/47579229/Scripting.)
_BARE_VALUE = re.compile(r"[A-Za-z0-9._/:,%-]+")


def _quote_if_needed(value: str) -> str:
    """Write a value of the tree into a RouterOS ``key=value``.

    Every value the renderer takes from the tree goes through here (or
    into a ``"..."`` through :func:`_escape`): a value is the config's
    text, and a character RouterOS reads as script, left bare, is a
    command on the device that imports the output.  A value of the
    bare characters is written as it stands, the common case; any
    other is written as a string, escaped."""
    if _BARE_VALUE.fullmatch(value):
        return value
    return f'"{_escape(value)}"'


def _yes_no(flag: bool) -> str:
    return "yes" if flag else "no"


def _escape(value: str) -> str:
    """Escape a string for inclusion inside a RouterOS ``"..."`` literal.

    RouterOS treats ``\\`` as the escape introducer inside a quoted
    string, so a literal backslash must itself be doubled *before*
    double-quotes are escaped — otherwise ``a\\b`` renders as ``a\\b``
    where ``\\b`` is read back as a backspace escape, and a value
    containing ``"`` closes the literal early.  And ``$`` is escaped
    (``\\$``): inside a string RouterOS substitutes ``$name`` with a
    variable and ``$[...]`` / ``$(...)`` with what a command or an
    expression returns, so a description holding ``$[/system reset-configuration]``
    was that command on the device that imported the output.  A
    RouterOS export escapes it the same way (``value="\\$(HOSTNAME)"``).
    Used by :func:`_quote_if_needed`; the parse-side
    :func:`~netcanon.migration.codecs.mikrotik_routeros.parse._unescape`
    reverses it.  Backslash first (order matters)."""
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("$", "\\$")
    )


def _render_vrrp(
    tree: CanonicalIntent,
) -> tuple[list[str], list[tuple[str, int, str]], list[tuple[str, int, str]]]:
    """Emit ``/interface vrrp`` add lines + per-VIP ``/ip address`` rows.

    RouterOS models a VRRP group as a top-level pseudo-interface
    declared in ``/interface vrrp``; the virtual IP lives on a
    separate ``/ip address add address=X/Y interface=<pseudo-name>``
    line.  This helper produces three return values:

    1. ``vrrp_lines`` — body lines for the ``/interface vrrp`` section
       (one ``add ...`` per canonical group).
    2. ``v4_rows`` — extra ``(ip, prefix, pseudo-name)`` tuples for
       the caller to merge into the ``/ip address`` section.  IPv4
       VIPs ride the same section as regular interface addresses.
    3. ``v6_rows`` — IPv6 VIPs for the ``/ipv6 address`` section.

    Each instance has a name of its own (:func:`_vrrp_instance_name`):
    the first group of an id, in the order of the tree, is
    ``vrrp<vrid>`` as it always was, and a later group of the same id
    is ``vrrp<vrid>-<parent>``, then ``-2``, ``-3``.  RouterOS puts a
    virtual address on an instance by its NAME, so two instances of one
    name are one interface to every line that names it: until 0.8.2
    every instance was ``vrrp<vrid>``, and two groups with one id on
    two interfaces -- one id for each VLAN -- read back as one group,
    on the second interface, holding both addresses.  A name is free
    where no instance and no interface of the tree has it, and a tree
    whose names collide all the same is refused (``RenderError``)
    rather than written.  The trade-off: a group added LATER in the
    tree renames nothing, while one added ahead of the first group of
    its id takes ``vrrp<vrid>`` from it.  A RouterOS source's own
    instance names are not kept: the tree has no field for them.

    Groups carrying ``mode != "vrrp"`` (HSRP, CARP, anycast) cannot
    be rendered to RouterOS — they emit a ``# review:`` comment in
    the section body explaining the gap, with the group skipped from
    the address emit.  Mirrors the per-user review-comment pattern in
    the ``/user`` render block.

    VIP prefix-length recovery (#22):
    * ``CanonicalVRRPGroup.virtual_ip_prefix`` / ``virtual_ip6_prefix``
      carry the VIP mask when the source modelled it (the MikroTik parser
      stashes it via the ``/ip[v6] address`` post-pass); render prefers it so
      a same-vendor round-trip preserves the on-wire netmask.
    * When the group carries no prefix (``0`` — the cross-vendor case, where
      the source VIP had no independent mask) we fall back to the parent
      interface's first ipv4 prefix, and ``/128`` host-form for IPv6.
    """
    vrrp_lines: list[str] = []
    v4_rows: list[tuple[str, int, str]] = []
    # The names an instance may not take: every interface of the tree,
    # and each instance's own once it is chosen.
    taken = {iface.name for iface in tree.interfaces}
    numbers: dict[str, int] = {}
    # An output of RouterOS 7 from RouterOS 7: its header (the
    # same-vendor echo) tells the parser that a group with no
    # ``version=`` runs RouterOS 7's own.
    seven = _ros_major(same_vendor_version(
        tree, vendor_id="mikrotik_routeros", default="",
    )) == 7
    v6_rows: list[tuple[str, int, str]] = []

    for iface in tree.interfaces:
        for group in iface.vrrp_groups:
            if group.mode != "vrrp":
                # HSRP / CARP / anycast — surface review comment and
                # skip; RouterOS has no native equivalent for any of
                # those wire protocols.
                vrrp_lines.append("# review: " + review(
                    f"vrrp_groups[{group.group_id}] on {iface.name!r} has "
                    f"mode={group.mode!r} which RouterOS does not natively "
                    f"support"
                ))
                continue
            held = _a_version_routeros_cannot_key(group, iface.name, seven=seven)
            if held:
                # Not written at all: as version 3 it would carry no
                # key, which leaves the output less protected than its
                # source, and as version 2 it would not peer with the
                # other routers of the group.
                vrrp_lines.append("# review: " + review(
                    held, f"interface {iface.name}, vrrp {group.group_id}",
                ))
                continue
            pseudo_name = _vrrp_instance_name(group.group_id, iface.name, taken, numbers)
            if pseudo_name in taken:
                # Two interfaces of one name would carry each other's
                # addresses.  No interface name is said: a refusal is
                # logged.
                raise RenderError(
                    f"the name chosen for VRRP group {group.group_id} is "
                    "already the name of another VRRP instance or of an "
                    "interface of the output"
                )
            taken.add(pseudo_name)
            parts = [
                "add",
                f"interface={_quote_if_needed(iface.name)}",
                f"name={_quote_if_needed(pseudo_name)}",
                f"vrid={group.group_id}",
            ]
            # ``priority=100`` is the IETF default; omit when equal so
            # the wire output stays terse for the common case.
            if group.priority != 100:
                parts.append(f"priority={group.priority}")
            if not group.preempt:
                parts.append("preemption-mode=no")
            if group.advertisement_interval not in (0, 1):
                parts.append(f"interval={group.advertisement_interval}s")
            auth_kv = _routeros_auth_kv(group)
            # The version the source runs, else 2 where a key is
            # written (:func:`_routeros_auth_kv`), else none: the
            # router's own default.  Left out where it is RouterOS 7's
            # own in an output of RouterOS 7, as the device prints it.
            version = group.vrrp_version or (2 if auth_kv else None)
            if version is not None and not (
                seven and version == VRRP_VERSION_NOT_STATED["mikrotik_routeros"]
            ):
                parts.append(f"version={version}")
            # IPv6 VRRPv3 uses ``v3-protocol=ipv6``; emit it when the
            # group carries v6 VIPs so RouterOS picks the right family.
            if group.virtual_ipv6s:
                parts.append("v3-protocol=ipv6")
            parts.extend(auth_kv)
            if group.authentication and not auth_kv:
                vrrp_lines.append("# review: " + review(
                    "RouterOS authenticates a group in version 2 of VRRP, which "
                    "has no IPv6 address: the group is written with none"
                    if typed_key(group.authentication)
                    else why_not_written(group.authentication, "RouterOS"),
                    f"interface {iface.name}, vrrp {group.group_id} authentication",
                ))
            vrrp_lines.append(" ".join(parts))

            # /ip address VIP rows — prefer the prefix the group carried
            # (#22: MikroTik source stashes it), else fall back to the parent's
            # first ipv4 prefix.  Without the group prefix a same-vendor
            # round-trip silently rewrote e.g. a /28 VIP to the parent's /24.
            v4_prefix = group.virtual_ip_prefix or (
                iface.ipv4_addresses[0].prefix_length
                if iface.ipv4_addresses else 32
            )
            for vip in group.virtual_ips:
                v4_rows.append((vip, v4_prefix, pseudo_name))
            # /ipv6 address VIP rows.
            v6_prefix = group.virtual_ip6_prefix or (
                iface.ipv6_addresses[0].prefix_length
                if iface.ipv6_addresses else 128
            )
            for vip6 in group.virtual_ipv6s:
                v6_rows.append((vip6, v6_prefix, pseudo_name))
    return vrrp_lines, v4_rows, v6_rows


def _vrrp_instance_name(
    vrid: int, parent: str, taken: set[str], numbers: dict[str, int] | None = None,
) -> str:
    """The name of the ``/interface vrrp`` instance of group *vrid* on
    the interface *parent*: the first of ``vrrp<vrid>``,
    ``vrrp<vrid>-<parent>``, ``vrrp<vrid>-<parent>-2``, ... that
    *taken* does not hold.  The caller adds it to *taken*.

    *numbers* keeps, for each ``vrrp<vrid>-<parent>``, the number its
    search reached, so that the caller who passes the same dict for
    every group asks each name once: N groups of one id on one
    interface (a pasted config can hold thousands) cost N lookups, not
    N squared.
    """
    name = f"vrrp{vrid}"
    if name not in taken:
        return name
    base = f"{name}-{parent}"
    reached = {} if numbers is None else numbers
    n = reached.get(base, 1)
    found = base if n == 1 else f"{base}-{n}"
    while found in taken:
        n += 1
        found = f"{base}-{n}"
    reached[base] = n
    return found


def _routeros_auth_kv(group: CanonicalVRRPGroup) -> list[str]:
    """The words of *group*'s key, none where it has none RouterOS can
    be given.

    * ``plain:<key>`` → ``authentication=simple password=<key>``
    * ``ah:<key>`` and ``md5:<key>`` → ``authentication=ah
      password=<key>``: MikroTik's ``ah`` is HMAC-MD5, and RouterOS has
      no other digest.  Whether a router of another vendor that runs
      MD5 takes it is not established.

    ``version=2`` goes with them (the caller writes it): a VRRP
    interface is version 3 where nothing says otherwise, and MikroTik
    gives authentication for version 2 alone ("VRRP": "VRRPv2 supports
    three authentication modes").  Version 2 has no IPv6, so a group
    with an IPv6 address gets no key.  A group whose source states
    version 3 and a key is not written at all
    (:func:`_a_version_routeros_cannot_key`).
    """
    typed = typed_key(group.authentication)
    if typed is None or group.virtual_ipv6s:
        return []
    scheme, key = typed
    return [
        f"authentication={'simple' if scheme == 'plain' else 'ah'}",
        f"password={_quote_if_needed(key)}",
    ]


def _a_version_routeros_cannot_key(
    group: CanonicalVRRPGroup, interface: str, *, seven: bool = False,
) -> str:
    """Why *group*, a group of *interface*, is not written, or ``""``
    where it is.

    A group whose source states VRRP version 3 and a key: version 3
    carries no authentication (RFC 5798), so the key had no effect on
    the wire, and RouterOS takes a key in version 2 alone (MikroTik,
    "VRRP": "VRRPv2 supports three authentication modes"), which the
    routers of the group do not run.  Whether the group is meant to
    run without the key is the operator's to say: the line says what
    is known, and the group is not written without it.  A group whose source states version 2 and an IPv6
    virtual address states what no router runs: version 2 has no IPv6
    (MikroTik: "VRRPv3 is required for IPv6").  Each is held rather
    than written as one of the two.

    Not in an output of RouterOS 7 from RouterOS 7 (*seven*): there a
    group of version 3 with a key is what its device runs, and it is
    written as the device prints it, the key and no ``version=``.
    """
    if group.vrrp_version == 3 and group.authentication and not seven:
        return (
            f"VRRP group {group.group_id} of {interface!r} is not written: "
            "its source states VRRP version 3 and a key, and version 3 "
            "carries no authentication (RFC 5798), so the key had no "
            "effect on the wire; RouterOS takes a key in version 2 alone, "
            "which the other routers of the group do not run; write the "
            "group by hand without the key if that is meant"
        )
    if group.vrrp_version == 2 and group.virtual_ipv6s:
        return (
            f"VRRP group {group.group_id} of {interface!r} is not written: "
            "its source states VRRP version 2 and an IPv6 virtual address, "
            "and version 2 has "
            "no IPv6 address"
        )
    return ""


def _a_free_name(name: str, taken: set[str]) -> str:
    """*name*, or ``<name>-<n>`` for the first ``n`` from 2 that no
    name in *taken* has; it is added to *taken*."""
    found, n = name, 1
    while found in taken:
        n += 1
        found = f"{name}-{n}"
    taken.add(found)
    return found


def _port_of_unit(name: str) -> str | None:
    """The port a sub-interface named ``<port>.<unit>`` is a unit of.

    ``ether2.10`` is a unit of ``ether2``.  ``None`` for a name that is
    not a port, a dot and ASCII digits.
    """
    port, dot, unit = name.rpartition(".")
    if dot and port and unit.isascii() and unit.isdigit():
        return port
    return None


def _vlan_id_for(
    iface: CanonicalInterface, ids_by_name: dict[str, int],
) -> int | None:
    """Find the 802.1Q tag of a VLAN interface.

    The VLAN the port translator read for it comes first: an entry of
    the port map can call the interface of VLAN 10 ``users``, or
    ``vlan20``, and its tag is 10.  Then the canonical VLAN record whose
    ``name`` matches the interface —
    its ``id`` is the authoritative tag.  Fall back to the ``vlanN``
    name-digit convention only when no record matches (i.e. the tag equals
    the name suffix).  Consulting the record FIRST is required because an
    interface's name digits can differ from its tag (e.g. ``name=vlan202``
    carrying ``vlan-id=20``); the old name-first order rendered the wrong
    tag (202) AND, by poisoning the rendered-id dedup set, emitted a phantom
    duplicate for the real tag.

    *ids_by_name* is the tree's VLAN list as the renderer reads it
    once (:func:`.._helpers.vlan_ids_by_name`): looked through for
    each VLAN interface, it cost the interfaces times the VLANs.
    """
    if iface._of_vlan is not None:
        return iface._of_vlan
    if iface.name in ids_by_name:
        return ids_by_name[iface.name]
    m = re.match(r"^vlan(\d+)$", iface.name, re.IGNORECASE)
    if m:
        return int(m.group(1))
    return None


#: Each canonical SNMPv3 authentication protocol RouterOS has, as the
#: router names it: ``authentication-protocol`` is MD5, SHA1, SHA256,
#: SHA384 or SHA512 (MikroTik, CLI reference, ``/snmp community``,
#: 7.26).  RouterOS has no SHA-224.
_SNMPV3_AUTH = {
    "md5": "MD5", "sha": "SHA1", "sha256": "SHA256",
    "sha384": "SHA384", "sha512": "SHA512",
}

#: Each canonical SNMPv3 privacy protocol RouterOS has, as the router
#: names it: ``encryption-protocol`` is DES, AES (AES-128, RFC 3826) or
#: AES256 (the same page).  RouterOS has no AES-192 and no 3DES.
_SNMPV3_PRIV = {
    "des": "DES", "aes": "AES", "aes128": "AES", "aes256": "AES256",
}


def _built_in_community_off(targets: list[str]) -> list[str]:
    """The lines for an SNMP service that runs with no community written.

    RouterOS has a community of its own: ``public``, read-only, from
    every address (MikroTik, SNMP).  The first community written takes
    its record over; with none, the service the output turns on would
    answer everyone by that name.

    ``trap-community`` is that record too where nothing names another,
    and no page read says whether RouterOS sends traps as a record that
    is switched off.  So where *targets*, the hosts sent v1 / v2c traps,
    are written, the line says what to check, and holds the job.
    """
    said = (
        "# no community is translated: the built-in one, which "
        "answers every address, is switched off"
    )
    if targets:
        said = "# " + review_line(
            "/snmp trap-target",
            "no community is translated, so the built-in one, which answers "
            "every address, is switched off. RouterOS sends its v1/v2c traps "
            "as that record, and may send none now: check that they arrive, "
            "or add a community of your own and name it as trap-community",
        )
    return [said, "set [ find default=yes ] disabled=yes"]


def snmpv3_protocols_lacked(user) -> list[str]:
    """Each protocol of an SNMPv3 *user* RouterOS has no value for
    (:func:`netcanon.migration._usm_keys.protocols_lacked`)."""
    return protocols_lacked(user, _SNMPV3_AUTH, _SNMPV3_PRIV)


def refuses_snmpv3_user(user, source_vendor: str) -> bool:
    """Whether an SNMPv3 user is written as a review line in place of
    the user, because a key of it cannot be used on RouterOS
    (:mod:`netcanon.migration._usm_keys`).

    The renderer asks it, and the codec's
    :meth:`~netcanon.migration.codecs.base.CodecBase.refuses_snmpv3_user`
    asks it of the same tree for the job's warning.
    """
    return bool(user.auth_protocol or user.priv_protocol) and not user_usm_is_migratable(
        user, source_vendor, "mikrotik_routeros",
    )
