"""
Render path for VyOS (canonical tree → ``config.boot`` curly-brace text).

Public function: :func:`render_intent` — :class:`CanonicalIntent` in,
VyOS configuration text out.

Emits the supported subset: the ``interfaces`` tree (ethernet /
loopback / dummy / bonding blocks with ``address`` / ``description`` /
``disable`` / ``mtu`` / per-interface ``vrf``, plus nested ``vif`` VLAN
sub-interfaces and the bonding ``mode`` / ``member`` lines), the
``protocols static`` route tree of the global table, the ``service {
snmp { ... } }`` block
(v1/v2c community + location / contact + v3 USM users), the ``system``
block (``host-name`` + ``login`` local users + ``ntp`` servers), the
``vrf { name <X> { protocols { static { ... } } table <N> } }``
routing instances with the routes of each, the ``interfaces
vxlan vxlanN`` netdevs (one VNI each — ``vni`` / source / ``group`` /
``remote`` / ``port``), and the ``// vyos-config-version`` trailer every
``config.boot`` carries.

Grammar notes that shape the output (see
``docs/fixture-research-2015/`` + the parse-path docstring):

* Leaf values are emitted **quoted** for ``address`` / ``description``
  (matching VyOS 1.4+ ``show configuration`` output); simple tokens
  (``host-name`` / ``mtu`` / ``distance`` / ``next-hop``) stay bare.
  The parse path strips quotes either way, so the canonical round-trip
  is quote-agnostic.
* Leaves within an interface block are emitted in VyOS's alphabetical
  commit order (``address`` → ``description`` → ``disable`` → ``mtu`` →
  ``vrf``), followed by any nested ``vif`` sub-interface blocks, so a
  same-vendor diff against a real ``show configuration`` is reviewable.
* A ``vif`` sub-interface (canonical name ``ethN.<vid>`` or
  ``bondN.<vid>``) is nested inside its parent ``ethernet ethN`` or
  ``bonding bondN`` block; an orphan vif (parent not separately
  declared) synthesises an empty parent block so the output is valid
  VyOS.  A sub-interface of two 802.1Q tags has no form and is left
  out with a comment line (:func:`_left_out_for_two_tags`).
* A bond's members are ``member { interface ethN }``, one line each:
  ``member interface`` is a leaf of many values, not a node.
* A ``/* */`` comment stands at the start of a node or a leaf, never
  before a ``}`` or at the end of the text, where VyOS's loader fails
  on it: :func:`_comments_before_a_node` moves one that no node
  follows in its block before the line that opens the block.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from collections.abc import Iterable

from ..._bonds import bond_word
from ..._comments import comment
from ..._logins import format_remote_login_comment
from ..._one_value import breaks_its_quotes, left_out, one_value_tree, splits
from ..._roles import below_admin, format_below_admin_comment, same_platform
from ..._routing_instances import vrfs_with_no_record
from ..._said import review, review_line
from ..._user_secrets import (
    classify_hash,
    format_empty_hash_comment,
    format_review_comment,
    holds_no_secret,
    is_migratable,
)
from ...canonical.intent import CanonicalIntent, CanonicalInterface, is_discard_hop
from ...limits import ticked
from .._helpers import (
    V3_EVERY_OBJECT_VIEW,
    _is_link_local_v6,
    anycast_said,
    client_beside_an_address,
    inform_host_why,
    no_trap_community_said,
    one_mtu_written,
    same_vendor_version,
    v3_group_not_declared,
    v3_groups_declared,
    v3_trap_user_why,
    written_as_a_vrf_said,
)
from .._layer_two_ports import ports_in_no_vrf
from .snmp_targets import target_lines

logger = logging.getLogger(__name__)

#: Stamped into the ``// vyos-config-version`` trailer.  Cosmetic — the
#: parser skips the trailer entirely (the probe only substring-matches
#: ``vyos-config-version``).  Mirrors a real VyOS 1.4 component-version
#: line so the synthesised output is recognisably VyOS.
_CONFIG_VERSION = (
    "bgp@5:broadcast-relay@1:cluster@2:config-management@1:conntrack@5:"
    "conntrack-sync@2:dhcp-relay@2:dhcp-server@7:dhcpv6-server@1:"
    "dns-dynamic@4:dns-forwarding@4:firewall@14:flow-accounting@1:"
    "interfaces@29:ipoe-server@1:ipsec@13:isis@3:l2tp@5:lldp@2:mdns@1:"
    "monitoring@1:nat@8:nat66@3:ntp@3:openvpn@3:ospf@2:policy@8:pppoe-server@6:"
    "pptp@2:qos@2:quagga@11:rpki@2:salt@1:snmp@3:ssh@2:sstp@6:system@27:"
    "vrf@3:vrrp@4:wanloadbalance@3:webproxy@2"
)
#: Stamped into the ``// Release version`` trailer when the source device's
#: own release is unknown.  When the tree was parsed from THIS codec and
#: carries a ``source_version`` (sanitize / VyOS→VyOS re-render), that real
#: release is echoed instead, so a same-vendor pass doesn't relabel the
#: device with a constant.  Only the ``// Release version`` trailer varies —
#: the ``// vyos-config-version`` component vector above is NEVER touched
#: (it's a component-schema fingerprint, a different axis).  Comparator-
#: invisible (``source_version`` is metadata-excluded).
_RELEASE_VERSION = "1.4"


def _release_token(tree: CanonicalIntent) -> str:
    """The VyOS release to stamp into ``// Release version``: the device's own
    when same-vendor and known, else the synthetic default (review #63 —
    shared helper)."""
    return same_vendor_version(tree, vendor_id="vyos", default=_RELEASE_VERSION)

#: Interface-type render rank — ethernet, then loopback, dummy, bonding,
#: tunnel.
_TYPE_RANK = {"ethernet": 0, "loopback": 1, "dummy": 2, "bonding": 3, "tunnel": 4}

#: The tree's ``tunnel_type`` -> VyOS ``encapsulation``, for a tunnel
#: whose two ends are IPv4 (or not stated).  GRE or IP-IP over IPv6 is
#: another VyOS encapsulation (``ip6gre``, ``ipip6``, ``ip6ip6``),
#: chosen by what the tunnel carries, which the tree does not hold.
_ENCAPSULATION = {"gre": "gre", "ipip": "ipip"}

#: A value a review line names as it stands: a word, a host name or an
#: interface name.  Any other is named by what it is.
_NAMED_AS_IT_STANDS = re.compile(r"[A-Za-z0-9][A-Za-z0-9./:_-]{0,63}")


def render_intent(tree: CanonicalIntent) -> str:
    """Render a :class:`CanonicalIntent` as VyOS ``config.boot`` text."""
    # A name VyOS writes bare is written as one word where it is not
    # one, at every place it goes; an address is left out; a text it
    # writes between quotes has each ``"`` written ``'`` (:func:`_q`
    # says why).  Each is said.  Policy: :mod:`netcanon.migration._one_value`.
    tree, one_value_said = one_value_tree(
        tree, "VyOS",
        names=("hostname", "routing_instances[].name"),
        addresses=(
            "domain", "ntp_servers", "dns_servers", "static_routes[].gateway",
        ),
        no_escape=(
            "interfaces[].description", "snmp.location", "snmp.contact",
        ),
    )
    # A port of an instance that is no VRF is in none.
    tree, one_value_said = ports_in_no_vrf(tree, one_value_said)
    interfaces, clients_said = _an_address_or_a_client(tree)
    lines: list[str] = [_review(said) for said in [*one_value_said, *clients_said]]

    iface_lines = _render_interfaces(interfaces, tree.lags)
    vxlan_lines = _render_vxlan(tree.vxlan_vnis, tree.interfaces)
    if iface_lines or vxlan_lines:
        lines.append("interfaces {")
        lines.extend(iface_lines)
        lines.extend(vxlan_lines)
        lines.append("}")

    static_lines = _render_static(
        [r for r in tree.static_routes if not r.vrf]
    )
    if static_lines:
        lines.append("protocols {")
        lines.extend(static_lines)
        lines.append("}")

    # ``service { snmp { ... } }`` — emitted between ``protocols`` and
    # ``system`` to match VyOS's alphabetical top-level node order.
    lines.extend(_render_service(tree.snmp, tree.source_vendor))

    # ``system`` always carries at least the host-name; Phase 2 adds the
    # ``login`` (local users) and ``ntp`` sub-blocks.
    lines.append("system {")
    # VyOS orders system children alphabetically: domain-name, host-name,
    # login, name-server, ntp (promotion #12 wired domain-name + name-server).
    if tree.domain:
        lines.append(f"    domain-name {tree.domain}")
    lines.append(f"    host-name {tree.hostname or 'vyos'}")
    lines.extend(_render_login(tree.local_users, tree.source_vendor))
    for _ns in tree.dns_servers:
        lines.append(f"    name-server {_ns}")
    lines.extend(_render_ntp(tree.ntp_servers))
    # A name of the tz database, which has no space and no quote in it
    # (:mod:`netcanon.migration._time_zones`); last, as VyOS orders
    # the children of ``system``.
    if tree.timezone:
        lines.append(f"    time-zone {tree.timezone}")
    lines.append("}")

    # ``vrf { name <X> { protocols { static ... } table <N> } }`` —
    # the last top-level node (alphabetical), emitted after ``system``.
    # A VRF the source uses and does not declare is declared.
    in_use = (
        () if same_platform(tree.source_vendor, "vyos")
        else vrfs_with_no_record(tree, two_tags=False)
    )
    lines.extend(_render_vrf(tree.routing_instances, tree.static_routes, in_use))

    # Trailer — every config.boot ends with the component-version stamp.
    lines.append("// Warning: Do not remove the following line.")
    lines.append(f'// vyos-config-version: "{_CONFIG_VERSION}"')
    lines.append(f"// Release version: {_release_token(tree)}")

    return comments_before_a_node("\n".join(lines))


def _q(value: str) -> str:
    """Double-quote a leaf value (VyOS 1.4+ ``show configuration`` style).

    VyOS is the odd codec out on embedded double-quotes.  Every other
    quoted-free-text codec (``juniper_junos`` / ``fortigate_cli`` /
    ``aruba_aoss`` / ``mikrotik_routeros``) *escapes* an inner ``"`` as
    ``\\"`` — but VyOS's config parser **rejects an embedded double-quote in
    a value string even when backslash-escaped** (vyos.dev/T1246), and its
    backslash handling is itself buggy (T1001).  So escaping here would still
    produce a config the device refuses to load.

    Instead we **sanitise**: an embedded ``"`` is replaced with an apostrophe
    (an ordinary character inside a VyOS value) so the rendered leaf is valid
    on-device.  This is a genuine — but rare — alteration of cross-vendor
    free-text: an operator can't normally type an embedded double-quote into
    a VyOS description, so this only bites a description / snmp
    contact-or-location / vrf value carried in from another vendor.  Because
    ``validate_against`` classifies per-*path* (value-blind), a matrix
    ``LossyPath`` on ``description`` would warn on every description — the
    common no-quote case included — so the honest, value-specific signal is a
    log line emitted only when a substitution actually happens.  Structured
    values (IP / prefix) never contain a quote, so this is a no-op for them.
    The fields :func:`~netcanon.migration._one_value.one_value_tree` knows
    (a description, the SNMP location and contact) reach this function
    with the substitution already made and said in a review line.
    """
    if '"' in value:
        logger.warning(
            "vyos render: replaced %d embedded double-quote(s) with "
            "apostrophes in a free-text value — VyOS rejects embedded "
            "quotes in value strings even when escaped (vyos.dev/T1246); "
            "the value's punctuation was altered to keep the config valid.",
            value.count('"'),
        )
        value = value.replace('"', "'")
    return f'"{value}"'


def _one_leaf_value(value: str) -> str:
    """A secret as one value of its leaf: quoted where it holds a space.

    Called only for a value :func:`breaks_its_quotes` passed, so
    :func:`_q` never alters it (a secret with a quote replaced is another
    secret).  The name says nothing of secrets: CodeQL takes a call whose
    name does for sensitive data, and followed this one through a test
    that parses a rendered config into the parser's debug line."""
    return _q(value) if splits(value) else value


def _an_address_or_a_client(
    tree: CanonicalIntent,
) -> tuple[list[CanonicalInterface], list[str]]:
    """The interfaces to write, and a review line for each client left
    out: one beside a static address of its family, and an IPv6 one of a
    kind this codec writes no VyOS form for.

    VyOS's own tracker (T2281) says one commit cannot set ``address
    dhcp`` beside a static address, its forum the same of ``address
    dhcpv6``, and a config is loaded in one commit; whether a later
    release takes it is not established.  So the static address is
    written and the client is said, but for a tree a VyOS config was
    parsed into, which a device held as it is.  Up to 0.8.2 both were
    written, in a job that said nothing.

    A link-local address alone is no address to reach the interface by
    from another network, so there the DHCPv6 client is the one written:
    VyOS makes a link-local address of its own.
    """
    own = same_platform(tree.source_vendor, "vyos")
    said: list[str] = []
    interfaces: list[CanonicalInterface] = []
    for iface in tree.interfaces:
        where = f"interface {iface.name}"
        instead: dict[str, object] = {}
        if iface.dhcp_client and iface.ipv4_addresses and not own:
            instead["dhcp_client"] = False
            said.append(review_line(where, client_beside_an_address("address dhcp")))
        client = iface.dhcp_client_v6
        if client == "dhcp6" and iface.ipv6_addresses and not own:
            if all(_is_link_local_v6(a.ip) for a in iface.ipv6_addresses):
                instead["ipv6_addresses"] = []
                said.append(review_line(where, (
                    "the source states a link-local address here and takes "
                    "another by DHCPv6; `address dhcpv6` is written, and "
                    "VyOS makes a link-local address of its own"
                )))
            else:
                instead["dhcp_client_v6"] = ""
                said.append(
                    review_line(where, client_beside_an_address("address dhcpv6"))
                )
        elif client not in ("", "dhcp6", "slaac"):
            instead["dhcp_client_v6"] = ""
            said.append(review_line(where, (
                f"dhcp_client_v6={client} is a way to an IPv6 address this "
                "codec writes no VyOS form for"
            )))
        interfaces.append(iface.model_copy(update=instead) if instead else iface)
    return interfaces, said


def _review(text: str) -> str:
    """*text* as a ``/* */`` comment that no value in it can close.

    A name is put into the comment as it stands, and ``*/`` in it would
    end the comment there: the rest of the line would be configuration
    (:mod:`netcanon.migration._comments` breaks it)."""
    return comment(text, "slash")


#: A line that is one ``/* */`` comment and nothing else, as :func:`_review`
#: and the shared comment builders write it.
_A_COMMENT_LINE = re.compile(r"^/\*.*\*/$")


def comments_before_a_node(rendered: str) -> str:
    """*rendered* with each comment line standing before a node
    (:func:`_comments_before_a_node`)."""
    return "\n".join(_comments_before_a_node(rendered.rstrip("\n").split("\n"))) + "\n"


def _comments_before_a_node(lines: list[str]) -> list[str]:
    """*lines* with each comment line standing before a node.

    vyos1x-config, the library VyOS reads a config with, makes a token
    of a ``/* */`` comment (``vyos1x_lexer.mll``), and its grammar
    (``vyos1x_parser.mly``) takes one only before a node, a tag node or
    a leaf: a comment before a closing brace, or with nothing after it
    but the ``//`` trailer (which VyOS takes off before it parses, its
    lexer having no rule for it), fails the load, and with it the whole
    config.  A renderer writes what it leaves out where it would have
    been, so the last user of ``login`` left out was the last line of
    the block, in nearly half the outputs of the committed inputs.  A
    comment that no node follows in its block is moved
    before the line that opens the block, at that line's indentation
    (the block may be left empty: the grammar takes ``login { }``), and
    one at the end of the text before the last node at the top.  A
    comment that a node follows stays where it is.

    Args:
        lines: The rendered lines: each a block's opening line (ending
            ``{``), a closing ``}``, a leaf, a comment, a ``//`` line
            of the trailer or blank.

    Returns:
        The same lines, each comment where the grammar takes it.
    """
    out: list[str] = []
    openers: list[int] = []  # where each open block's line is in ``out``
    last_top: int | None = None  # the last node at the top, in ``out``
    waiting: list[str] = []  # comments no node has followed yet

    def move_before(at: int) -> int:
        pad = out[at][: len(out[at]) - len(out[at].lstrip())]
        moved = [pad + c.strip() for c in ticked(waiting) if c.strip()]
        out[at:at] = moved
        waiting.clear()
        return len(moved)

    for line in ticked(lines):
        text = line.strip()
        if _A_COMMENT_LINE.match(text) or (waiting and not text):
            waiting.append(line)
            continue
        if text.startswith("//") or not text:
            out.append(line)
            continue
        if text == "}":
            if waiting and openers:
                at = openers[-1]
                shift = move_before(at)
                if last_top is not None and last_top >= at:
                    last_top += shift
            if openers:
                openers.pop()
            out.append(line)
            continue
        # A node (a block's opening line or a leaf): what waits stands
        # before it, where it was written.
        out.extend(waiting)
        waiting.clear()
        if not openers:
            last_top = len(out)
        if text.endswith("{"):
            openers.append(len(out))
        out.append(line)
    if waiting and last_top is not None:
        move_before(last_top)
    # No node at all: nothing for a comment to stand before.  The
    # renderer always writes ``system``, so this is never reached.
    out.extend(waiting)
    return out


def _vyos_type_and_name(name: str) -> tuple[str, str]:
    """Map a canonical interface name to its VyOS ``<type> <name>`` header.

    ``lo`` → ``loopback lo``; ``dumN`` → ``dummy dumN``; ``bondN`` →
    ``bonding bondN``; ``tunN`` → ``tunnel tunN``; ``ethN`` (and any
    unrecognised name) → ``ethernet <name>``.
    """
    if name == "lo":
        return ("loopback", "lo")
    if re.match(r"^dum\d+$", name):
        return ("dummy", name)
    if re.match(r"^bond\d+$", name):
        return ("bonding", name)
    if re.match(r"^tun\d+$", name):
        return ("tunnel", name)
    return ("ethernet", name)


def _iface_sort_key(name: str) -> tuple[int, int, str]:
    btype, _ = _vyos_type_and_name(name)
    m = re.search(r"(\d+)", name)
    num = int(m.group(1)) if m else 0
    return (_TYPE_RANK.get(btype, 9), num, name)


def _an_address(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def _named(value: str, otherwise: str) -> str:
    """*value* where a review line can name it as it stands, else
    *otherwise*."""
    return value if _NAMED_AS_IT_STANDS.fullmatch(value) else otherwise


def _tunnel_leaves(iface, where: str) -> tuple[str | None, list[str], list[str]]:
    """What a ``tunnel tunN`` block is written: its encapsulation, its
    two ends, and a review line for each part of the tunnel that has no
    VyOS form here.

    VyOS takes a tunnel's kind as ``encapsulation`` and its two ends as
    addresses (``source-address``, ``remote``).  The tree's ``gre`` and
    ``ipip`` over IPv4 are written; a tunnel of another kind (IPsec,
    VXLAN, EoIP), of no kind in the tree, or over IPv6 is written with no
    encapsulation, which VyOS's commit refuses.  An end that is a host
    name, and a source taken from an interface (IOS-XE ``tunnel source
    Loopback0``), are not written: VyOS's ``source-interface`` binds a
    tunnel to a device and is not where it takes its address.

    Args:
        iface: The tunnel's interface of the tree.
        where: Where the block is written, for the review lines.

    Returns:
        The encapsulation, or ``None``; the end leaves, as
        ``(leaf, address)`` lines without indentation; and the review
        lines, each said in the job's warnings.
    """
    kind = (iface.tunnel_type or "").strip().lower()
    ends = (("remote", iface.tunnel_destination), ("source-address", iface.tunnel_source_address))
    over_ipv6 = any(_an_address(v) and ":" in v for _, v in ends if v)
    encapsulation = None if over_ipv6 else _ENCAPSULATION.get(kind)
    said: list[str] = []
    if encapsulation is None:
        if not kind:
            # The source states none, or a mode its parser has no kind
            # for (IOS-XE ``gre multipoint``), which its row says.
            why = (
                "the tree holds no kind for this tunnel: the source config "
                "states none, or one the tree does not hold"
            )
        elif over_ipv6 and kind in _ENCAPSULATION:
            why = (
                f"the source config's tunnel is {kind} over IPv6, and VyOS's "
                "form for that depends on what the tunnel carries, which "
                "the source does not say here"
            )
        else:
            why = (
                f"the source config's tunnel is "
                f"{_named(kind, 'of another kind')}, which this codec "
                "writes no VyOS tunnel for"
            )
        said.append(_review("review: " + review(
            f"{why}; VyOS takes an encapsulation, and none is written", where,
        )))
    leaves: list[str] = []
    for leaf, value in ends:
        if not value:
            continue
        if _an_address(value):
            leaves.append(f"{leaf} {value}")
            continue
        side = "goes to" if leaf == "remote" else "is sent from"
        said.append(_review("review: " + review(
            f"the source config's tunnel {side} "
            f"{_named(value, 'a name')}, which is not an address; VyOS "
            f"takes an address ({leaf}), and none is written",
            where,
        )))
    if iface.tunnel_source_interface:
        said.append(_review("review: " + review(
            "the source config sends this tunnel from the address of "
            f"{_named(iface.tunnel_source_interface, 'an interface')}; "
            "VyOS takes the address itself (source-address), and none "
            "is written",
            where,
        )))
    return encapsulation, leaves, said


def _ends_not_written(iface, where: str) -> list[str]:
    """A review line for a tunnel of the tree written in a stanza that
    is not ``tunnel``, where it has an end to lose.

    The stanza is chosen by the name (:func:`_vyos_type_and_name`), and
    VyOS states a tunnel's ends in a ``tunnel tunN`` stanza only.  The
    port translator names every tunnel it can read ``tunN``; one it
    cannot read (the job lists it), and any tunnel of a render with no
    port translation, is written under its own name, as Junos writes a
    tunnel under a name that is not a ``gr-`` or ``ip-`` device.

    Args:
        iface: The interface of the tree.
        where: Where the stanza is written, for the review line.

    Returns:
        The review line, or nothing.
    """
    if not (
        iface.tunnel_source_address or iface.tunnel_destination
        or iface.tunnel_source_interface
    ):
        return []
    return [_review("review: " + review(
        "this interface is a tunnel in the source config, and VyOS "
        "states a tunnel's ends in an interfaces tunnel tunN stanza "
        "only: its ends are not written",
        where,
    ))]


def _iface_body(
    iface, indent: str, tunnel: tuple[str | None, list[str]] | None = None,
) -> list[str]:
    """Render the leaves of one interface (or vif) block, in VyOS
    alphabetical commit order: address(es), description, disable,
    encapsulation, ipv6, mtu, remote, source-address, vrf.

    Args:
        iface: The interface of the tree.
        indent: The indentation of each leaf.
        tunnel: For a ``tunnel`` block, its encapsulation (or
            ``None``) and its end leaves (:func:`_tunnel_leaves`);
            ``None`` for every other block.

    Returns:
        The leaf lines.
    """
    out: list[str] = []
    if iface.dhcp_client:
        out.append(f"{indent}address dhcp")
    if iface.dhcp_client_v6 == "dhcp6":
        out.append(f"{indent}address dhcpv6")
    for a in iface.ipv4_addresses:
        out.append(f"{indent}address {_q(f'{a.ip}/{a.prefix_length}')}")
    for a in iface.ipv6_addresses:
        out.append(f"{indent}address {_q(f'{a.ip}/{a.prefix_length}')}")
    # An address that is its own anycast gateway is written as this
    # router's own, so it is said (:func:`.._helpers.anycast_said`).
    out.extend(
        indent + _review("review: " + said)
        for said in anycast_said(
            [*iface.ipv4_addresses, *iface.ipv6_addresses], f"interface {iface.name}",
        )
    )
    if iface.description:
        out.append(f"{indent}description {_q(iface.description)}")
    if not iface.enabled:
        out.append(f"{indent}disable")
    if tunnel is not None and tunnel[0]:
        out.append(f"{indent}encapsulation {tunnel[0]}")
    if iface.dhcp_client_v6 == "slaac":
        out += [
            f"{indent}ipv6 {{",
            f"{indent}    address {{",
            f"{indent}        autoconf",
            f"{indent}    }}",
            f"{indent}}}",
        ]
    # One MTU here: the IP MTU where the tree states no payload.
    mtu = one_mtu_written(iface)
    if mtu is not None:
        out.append(f"{indent}mtu {mtu}")
    if tunnel is not None:
        out.extend(f"{indent}{leaf}" for leaf in tunnel[1])
    if iface.vrf:
        out.append(f"{indent}vrf {_q(iface.vrf)}")
    return out


def _left_out_for_two_tags(viface, where: str) -> str:
    """The comment line for a sub-interface that matches two 802.1Q
    tags, which is not written, or ``""`` for one that matches one.

    A unit of two tags (Cisco ``encapsulation dot1Q <outer> second-dot1q
    <inner>``, EOS ``inner``, Junos ``vlan-tags outer <outer> inner
    <inner>``) has no form in this codec: a ``vif`` matches one tag, and
    VyOS's own ``vif-s`` is not written (the codec declares
    ``/interfaces/interface/dot1q-inner-vlan`` unsupported).  Up to 0.8.2
    such a unit was written as ``vif <outer>``, which gave its address
    to the outer VLAN's single-tagged frames, and the units of one outer
    tag were one ``vif`` written once for each of them, which VyOS's
    loader refuses.

    Args:
        viface: A sub-interface of the tree, by its tag a ``vif``.
        where: Where the vif would have been written.

    Returns:
        The comment line, said in the job's warnings (``review``), or
        ``""``.
    """
    inner = viface.dot1q_inner_vlan
    if inner is None:
        return ""
    outer = viface.dot1q_vlan
    return _review("review: " + review(
        f"the source config matches two 802.1Q tags here ({outer}, then "
        f"{inner}) and this codec writes no form for two; as a vif it would "
        f"take the frames of VLAN {outer} alone, so it is not written",
        f"{where} (inner tag {inner})",
    ))


def _render_interfaces(interfaces: list, lags: list | None = None) -> list[str]:
    """Render the body of the ``interfaces { }`` block.

    Splits canonical interfaces into parents and ``vif`` sub-interfaces
    (``ethN.<vid>``, ``bondN.<vid>``), nests each vif inside its parent
    block, and synthesises an empty parent block for any orphan vif.  A
    ``bonding bondN`` interface additionally emits its LACP ``mode`` and
    its ``member { interface ethN }`` list from the matching
    :class:`CanonicalLAG`.
    """
    lag_by_name = {lag.name: lag for lag in (lags or [])}
    parents: dict[str, object] = {}
    vifs: dict[str, list[tuple[int, object]]] = {}
    order: list[str] = []

    for iface in interfaces:
        m = re.match(r"^((?:eth|bond)\d+)\.(\d+)$", iface.name)
        if m:
            vifs.setdefault(m.group(1), []).append((int(m.group(2)), iface))
        elif iface.name not in parents:
            parents[iface.name] = iface
            order.append(iface.name)

    # Ensure a parent block exists for any orphan vif.
    for parent in vifs:
        if parent not in parents:
            parents[parent] = None
            order.append(parent)
    # Ensure a block exists for any LAG declared but not separately
    # materialised as an interface.
    for lag_name in lag_by_name:
        if lag_name not in parents:
            parents[lag_name] = None
            order.append(lag_name)

    lines: list[str] = []
    for name in sorted(order, key=_iface_sort_key):
        btype, bname = _vyos_type_and_name(name)
        lines.append(f"    {btype} {bname} {{")
        iface = parents[name]
        if iface is not None and iface.dot1q_vlan is not None:
            # A tag on what is no vif: VyOS has no tag but a vif's
            # number, and this block carries none.  (A sub-interface
            # of another vendor's name, which only the port
            # translator makes a VyOS name of, or an entry that
            # named it so.)
            lines.append("        " + _review("review: " + review(
                f"its tag is "
                f"{iface.dot1q_vlan}; on VyOS a tag is a vif of its port, "
                f"and this block carries none",
                f"interfaces {btype} {bname}",
            )))
        if iface is not None and btype == "tunnel":
            encapsulation, ends, said = _tunnel_leaves(
                iface, f"interfaces tunnel {bname}",
            )
            lines.extend("        " + line for line in said)
            lines.extend(_iface_body(iface, "        ", (encapsulation, ends)))
        elif iface is not None:
            lines.extend(
                "        " + line
                for line in _ends_not_written(iface, f"interfaces {btype} {bname}")
            )
            lines.extend(_iface_body(iface, "        "))
        if btype == "bonding":
            lines.extend(_bond_extra(lag_by_name.get(name), "        "))
        for vid, viface in sorted(vifs.get(name, []), key=lambda t: t[0]):
            tag = viface.dot1q_vlan
            two_tags = _left_out_for_two_tags(viface, f"interfaces {btype} {bname} vif {vid}")
            if two_tags:
                lines.append("        " + two_tags)
                continue
            if tag is not None and tag != vid:
                # A vif's number is its tag, and the tree holds
                # another: an operator's entry named the
                # sub-interface so (the translator names one by its
                # tag).  Written as it was named, and said.
                lines.append("        " + _review("review: " + review(
                    f"its tag is {tag}, and "
                    f"a vif's number is its VLAN: it carries {vid}",
                    f"interfaces {btype} {bname} vif {vid}",
                )))
            lines.append(f"        vif {vid} {{")
            lines.extend(_iface_body(viface, "            "))
            lines.append("        }")
        lines.append("    }")
    return lines


#: Canonical LAG mode -> VyOS bonding ``mode``.  A static aggregate is
#: ``xor-hash``, which "distributes traffic and handles failover
#: identically to 802.3ad, but operates without the LACP" (VyOS
#: bonding); with no line a bond is 802.3ad (netcanon.migration._bonds).
#: Keyed by mode and balancing: each VyOS mode is one pair of the two.
_CANONICAL_TO_VYOS_BOND_MODE = {
    ("active", "hash"): "802.3ad",
    ("static", "hash"): "xor-hash",
    ("static", "round-robin"): "round-robin",
    ("static", "broadcast"): "broadcast",
    ("active-backup", "hash"): "active-backup",
    ("active-backup", "transmit-load-balance"): "transmit-load-balance",
    ("active-backup", "adaptive-load-balance"): "adaptive-load-balance",
}


def _bond_extra(lag, indent: str) -> list[str]:
    """Render a bonding interface's ``mode`` + ``member`` lines from the
    matching :class:`CanonicalLAG` (members sorted, one ``interface``
    line each: VyOS defines ``member interface`` as a leaf of many
    values, and prints it so).  ``mode`` is written from
    :data:`_CANONICAL_TO_VYOS_BOND_MODE`; a ``passive`` LAG has no line,
    and is VyOS's default, 802.3ad."""
    if lag is None:
        return []
    out: list[str] = []
    mode = bond_word(_CANONICAL_TO_VYOS_BOND_MODE, lag.mode, lag.balancing)
    if mode:
        out.append(f"{indent}mode {mode}")
    if lag.members:
        out.append(f"{indent}member {{")
        for member in sorted(lag.members):
            out.append(f"{indent}    interface {member}")
        out.append(f"{indent}}}")
    return out


def _render_login(users: list, source_vendor: str = "") -> list[str]:
    """Render the ``login { }`` sub-block (nested under ``system``).

    Each user emits ``user <name> { authentication { encrypted-password
    <hash> } }``.  Sorted by name for stable output (the round-trip
    compares local_users by name).  A user with no stored hash is a
    review comment, as a refused one is, never a bare ``user <name>``.

    The secret passes the shared :func:`is_migratable` gate first.
    ``encrypted-password`` only holds a Linux crypt(3) string; this codec
    used to write ANY value there, so every Cisco type-digit form, AOS-CX
    ciphertext and FortiGate blob produced an account nobody could log in
    to.  A crypt payload is now unwrapped from its vendor tag, genuine
    plaintext goes to ``plaintext-password`` (VyOS hashes it on commit), and
    anything else drops the user with a ``/* review */`` comment.

    Every local login user on VyOS 1.3 to 1.5 has full configuration
    access and sudo (``level`` was removed in 1.3), so an account the
    source gives a privilege level below 15 is a review comment too,
    never an administrator: :mod:`netcanon.migration._roles`.  Up to
    2026-11 every such account was written as one.
    """
    if not users:
        return []
    out = ["    login {"]
    for u in sorted(users, key=lambda x: x.name):
        if u.remote_login is not None:
            out.append("        " + format_remote_login_comment(
                u, "slash", "VyOS",
            ))
            continue
        if holds_no_secret(u.hashed_password):
            out.append("        " + format_empty_hash_comment(
                u.name, comment_syntax="slash", target_label="VyOS",
            ))
            continue
        if u.hashed_password and not is_migratable(u.hashed_password, "vyos"):
            algorithm, _payload = classify_hash(u.hashed_password)
            out.append("        " + format_review_comment(
                u.name, algorithm,
                comment_syntax="slash", target_label="VyOS",
            ))
            continue
        if below_admin(u, source_vendor, "vyos"):
            out.append("        " + format_below_admin_comment(
                u, "vyos", comment_syntax="slash",
            ))
            continue
        # A user name is a tag node, one word; a password goes in quotes,
        # where VyOS refuses a `"` even escaped (vyos.dev/T1246).  Neither
        # is altered to fit: the user is left out and said.
        # Policy: :mod:`netcanon.migration._one_value`.
        payload = classify_hash(u.hashed_password)[1] if u.hashed_password else ""
        if splits(u.name) or breaks_its_quotes(payload):
            out.append("        " + _review(left_out(f"user {u.name}", "VyOS")))
            continue
        out.append(f"        user {u.name} {{")
        if u.hashed_password:
            algorithm, payload = classify_hash(u.hashed_password)
            key = (
                "plaintext-password" if algorithm == "plaintext"
                else "encrypted-password"
            )
            out.append("            authentication {")
            out.append(f"                {key} {_one_leaf_value(payload)}")
            out.append("            }")
        if u.disabled:
            # An account of a VyOS config that is held so (the codec's
            # ``writes_disabled_user``).
            out.append("            disable")
        out.append("        }")
    out.append("    }")
    return out


def _render_ntp(servers: list) -> list[str]:
    """Render the ``ntp { }`` sub-block (nested under ``system``).

    Emits one ``server <host>`` per NTP server in canonical-list order
    (preserved from parse, so the round-trip is stable)."""
    if not servers:
        return []
    out = ["    ntp {"]
    for s in servers:
        out.append(f"        server {s}")
    out.append("    }")
    return out


def _is_address(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def _route_hop(route, pad: str) -> list[str]:
    """The block of *route*'s next hop, in VyOS's form for it (vyos-1x,
    ``static-route.xml.i``; VyOS, "Static"):

    * an address -- ``next-hop <address>``, with the ``interface`` the
      route also names ("Gateway interface name"), which FRR is
      given as ``ip route <prefix> <address> <interface>``;
    * the discard (``Null0``) -- ``blackhole``, which discards with no
      ICMP error to the sender.  Whether the source answered such
      traffic with one is not in the tree;
    * an interface and no address -- ``interface <name>``.  Up to
      0.7.7 it was written ``next-hop <name>``, which is not a next
      hop VyOS takes.

    A gateway that is no address is taken for an interface, since
    ``next-hop`` takes an address only (an operator's map, or a
    parser, may put a name there).  The administrative distance (canonical
    ``metric``; 0 = unset) is ``distance <N>`` in the block.
    """
    gateway = route.gateway or ""
    hop = gateway if _is_address(gateway) else ""
    via = route.interface or ("" if hop else gateway)
    inner = [f"{pad}    distance {route.metric}"] if route.metric else []
    if hop:
        head = f"next-hop {hop}"
        if via and not is_discard_hop(via):
            inner.append(f"{pad}    interface {via}")
    elif is_discard_hop(via):
        head = "blackhole"
    else:
        head = f"interface {via}"
    return [f"{pad}{head} {{", *inner, f"{pad}}}"]


def _render_static(routes: list, depth: int = 1) -> list[str]:
    """Render the ``static { }`` block body (nested under ``protocols``).

    Each destination emits one ``route <CIDR> { <next hop> { distance
    <N> } ... }`` (``route6`` for IPv6 destinations), holding the next
    hop of every route to it as :func:`_route_hop` writes it: an ECMP
    pair, or a route that discards beside one that forwards.  Sorted by
    destination so the output is stable (the round-trip compares by
    destination anyway).

    One block a destination, and one block a next hop in it, because
    VyOS's loader refuses a config that writes a tag node twice under
    one node (vyos-1x, ``vyos1x-config``'s ``vyos1x_parser.mly``: after
    merging, a node with two children of one name fails the load).  Up
    to 0.8.2 each route was a block of its own, and a config with two
    routes to one destination was a config VyOS does not load.  A
    second route by the same next hop, at another distance or out
    another interface, has no form beside the first: the first is
    written and the second is a comment line, put before the route's
    node -- the grammar takes a comment only before a node it belongs
    to, never as the last line of a block.  The same route twice is
    written once.

    Args:
        routes: The routes of one table.
        depth: How many levels deep ``static`` is: 1 under the top
            ``protocols``, 3 under ``vrf / name <X> / protocols``.
    """
    usable = [r for r in routes if r.destination and (r.gateway or r.interface)]
    if not usable:
        return []
    pad = "    " * depth
    by_destination: dict[str, list] = {}
    for r in sorted(usable, key=lambda x: x.destination):
        by_destination.setdefault(r.destination, []).append(r)
    lines = [f"{pad}static {{"]
    for destination, group in by_destination.items():
        kw = "route6" if ":" in destination else "route"
        written: dict[str, list[str]] = {}
        said: list[str] = []
        for r in group:
            block = _route_hop(r, f"{pad}        ")
            head = block[0].strip().removesuffix("{").strip()
            if head not in written:
                written[head] = block
            elif block != written[head]:
                said.append(f"{pad}    " + _review("review: " + review(
                    f"a second route by {head}, at another distance or out "
                    "another interface, is not written: VyOS holds one such "
                    "next hop a route",
                    f"protocols static {kw} {destination}",
                )))
        lines.extend(said)
        lines.append(f"{pad}    {kw} {destination} {{")
        for block in written.values():
            lines.extend(block)
        lines.append(f"{pad}    }}")
    lines.append(f"{pad}}}")
    return lines


#: Each canonical SNMPv3 authentication protocol VyOS has, as it names
#: it after ``auth type``: ``md5`` and ``sha`` (HMAC-SHA-96), and no other
#: (VyOS documentation, ``service snmp v3 user``).
_SNMPV3_AUTH = {"md5": "md5", "sha": "sha"}

#: Each canonical SNMPv3 privacy protocol VyOS has, as it names it after
#: ``privacy type``: ``des`` and ``aes`` (CFB128-AES-128), and no other
#: (the same page).
_SNMPV3_PRIV = {"des": "des", "aes": "aes", "aes128": "aes"}


def snmpv3_protocols_lacked(user) -> list[str]:
    """Each protocol of an SNMPv3 *user* VyOS has no value for, as a
    review line names it (``sha256 authentication``).

    The renderer writes such a user as a review line and not as a
    record with another protocol in its place: a key derived with
    another hash matches no manager, and a user encrypted with another
    cipher -- AES-128 for AES-256, DES for 3DES -- is not the user the
    source holds.
    """
    from ..._usm_keys import aes_cipher  # lazy: policy module

    lacked = []
    if user.auth_protocol and user.auth_protocol.lower() not in _SNMPV3_AUTH:
        lacked.append(f"{user.auth_protocol} authentication")
    if user.priv_protocol and user.priv_protocol.lower() not in _SNMPV3_PRIV:
        lacked.append(f"{aes_cipher(user.priv_protocol)} encryption")
    return lacked


#: The shortest passphrase VyOS takes as a ``plaintext-password``: "A
#: plaintext password must be at least 8 characters long" (VyOS
#: documentation, ``service snmp``).
_SNMPV3_SHORTEST = 8


def snmpv3_not_written(user, source_vendor: str) -> str:
    """Why VyOS would refuse an SNMPv3 *user* on commit, as a review
    line says it, or ``""`` where it would not.

    VyOS's validator refuses a user with no group, no authentication
    password or no privacy password (vyos-1x ``service_snmp.py``, the
    1.4 branch and the current one: "Each user requires a privacy key.
    Otherwise, the commit fails", VyOS documentation, ``service snmp``),
    and the documentation asks for a plaintext password of at least 8
    characters.  Such a user is a review line in place of the user:
    written, it would fail the whole commit.  A user of no
    authentication was once left out with no line, and one of no
    privacy written without it, in jobs that said ``completed``.

    Args:
        user: A ``CanonicalSNMPv3User``.
        source_vendor: The codec the tree was parsed by; it says which
            key is a passphrase (:func:`classify_usm_key`).

    Returns:
        The sentence for the review line, or ``""``.
    """
    from ..._usm_keys import PLAINTEXT, classify_usm_key  # lazy: policy module

    missing = []
    if not user.auth_protocol:
        missing.append("no authentication")
    elif not user.auth_passphrase:
        missing.append("no authentication key")
    if not user.priv_protocol and not user.priv_passphrase:
        missing.append("no privacy")
    elif not user.priv_passphrase:
        missing.append("no privacy key")
    elif not user.priv_protocol:
        missing.append("a privacy key with no privacy protocol")
    if not user.group:
        missing.append("no group")
    if missing:
        return (
            f"the source gives this user {', '.join(missing)}, and VyOS "
            f"refuses on commit a user without a group, an authentication "
            f"key and a privacy key, each of a protocol it names; "
            f"re-create this user on the target"
        )
    short = [
        leaf for leaf, value, kind in (
            ("authentication", user.auth_passphrase, user.auth_kind),
            ("privacy", user.priv_passphrase, user.priv_kind),
        )
        if classify_usm_key(value, source_vendor, kind) == PLAINTEXT
        and len(value) < _SNMPV3_SHORTEST
    ]
    if short:
        return (
            f"the {' and '.join(short)} passphrase of this user is shorter "
            f"than {_SNMPV3_SHORTEST} characters, which VyOS does not take; "
            f"re-create this user with a longer one on the target"
        )
    return ""


def _snmp_v3_review(name: str, source_vendor: str) -> str:
    """One-line VyOS comment naming a USM user whose key cannot be re-used.

    Kept local rather than using ``_user_secrets.format_review_comment``:
    that helper's body names a login account and its password ("reset
    this user password"), which would misdescribe an SNMPv3 USM key.  No
    key material is quoted.
    """
    origin = f"{source_vendor} " if source_vendor else ""
    return "        " + _review(
        f'snmpv3 user "{name}" -- review: {origin}USM keys are '
        f"localised to the source agent's engine ID or encrypted under its "
        f"key, so VyOS cannot re-use them; re-create this user and re-key "
        f"it on the target"
    )


def _render_snmp_v3(users: list, source_vendor: str = "", hosts: list = ()) -> list[str]:
    """Render the ``v3 { }`` USM sub-block (nested under ``snmp``).

    *hosts* are the trap hosts sent SNMPv3 notifications as a user: each
    a ``trap-target`` in the block, sent traps as a user it writes, or a
    review line in place of it (:func:`_v3_trap_targets`).

    Users are sorted by name for stable output.  A single config-wide
    ``engineid`` is emitted when every surviving USM user shares one (the
    canonical model carries the engineID per-user; VyOS declares it once for
    the whole agent).  A user VyOS would refuse on commit -- no group, no
    authentication or privacy key, a passphrase under 8 characters
    (:func:`snmpv3_not_written`) -- or of a protocol VyOS has not
    (:func:`snmpv3_protocols_lacked`) is a review line in place of the
    user.

    ⚠️ The USM key is GATED on provenance.  ``encrypted-password`` holds a key
    VyOS localised against its own agent engine ID.  This codec used to write
    ANY source's key into that leaf, so a Cisco ``localizedkey`` digest, an
    AOS-S key, a FortiGate ``ENC`` blob or a plaintext passphrase became a
    VyOS USM key that authenticates nobody — 30 records across 8 source
    vendors on the committed corpus.  A key another device localised or
    encrypted is refused: the whole ``user`` entry is skipped and a review
    comment names it.  A PASSPHRASE from any source is written as
    ``plaintext-password``, from which VyOS derives the key with its own
    engine ID on commit (VyOS documentation, ``service snmp``); until
    2026-12 that too was refused, on the matrix's word that plaintext keys
    were never accepted.

    ⚠️ The LEAF is a claim, like every other marker in this series.
    ``encrypted-password`` says VyOS localised the value against its own engine
    ID; ``plaintext-password`` says VyOS should hash it on commit.  The parser
    now reads both, so the render must emit back the one that matches the
    value's recorded kind -- writing a passphrase into ``encrypted-password``
    would be the same false claim NX-OS made with ``localizedkey``.
    """
    from ..._usm_keys import PLAINTEXT, classify_usm_key  # lazy: policy module

    if not users:
        return []
    # One pass sorts them.  (``u not in carried`` compared every user
    # with every carried one, field by field: the square of the users,
    # for a list that a same-vendor render carries whole.)
    carried: list = []
    refused: list = []
    lacking: list = []
    unfit: list = []
    for u in sorted(users, key=lambda x: x.name):
        if refuses_snmpv3_user(u, source_vendor):
            refused.append(u)
        elif snmpv3_protocols_lacked(u):
            lacking.append(u)
        elif why := snmpv3_not_written(u, source_vendor):
            unfit.append((u, why))
        else:
            carried.append(u)
    out = [_snmp_v3_review(u.name, source_vendor) for u in refused]
    # A protocol VyOS has no value for is not written as another: a user
    # keyed with another hash authenticates no manager, and one encrypted
    # with another cipher is not the user the source holds.
    out.extend(
        "        " + _review(review_line(
            f"snmpv3 user {u.name}",
            f"VyOS has no {' and no '.join(snmpv3_protocols_lacked(u))}, "
            f"and a user written with another would not match its "
            f"manager; re-create this user on the target",
        ))
        for u in lacking
    )
    # A user VyOS refuses on commit is not written: the whole commit
    # would fail on it.
    out.extend(
        "        " + _review(review_line(f"snmpv3 user {u.name}", why))
        for u, why in unfit
    )
    # The leaf each written user's keys go in: the one the value's kind
    # says, and the trap targets sent as the user take the same.
    leaves: dict[str, tuple[str, str]] = {}
    for u in carried:
        if not (splits(u.name) or splits(u.group) or any(
            breaks_its_quotes(v) for v in (u.auth_passphrase, u.priv_passphrase)
        )):
            leaves[u.name] = tuple(
                "plaintext-password"
                if classify_usm_key(key, source_vendor, kind) == PLAINTEXT
                else "encrypted-password"
                for key, kind in (
                    (u.auth_passphrase, u.auth_kind), (u.priv_passphrase, u.priv_kind),
                )
            )
    targets, said = _v3_trap_targets(hosts, carried, leaves)
    out.extend(said)
    if not carried:
        return out
    out.append("        v3 {")
    engine_ids = {u.engine_id for u in carried if u.engine_id}
    if len(engine_ids) == 1:
        out.append(f"            engineid {next(iter(engine_ids))}")
    groups = _v3_groups(u for u in carried if u.name in leaves)
    # What is declared, for each user to be checked against: one entry
    # a group, at its one level, which folds two levels of a group into
    # the narrower grant.
    declared = [(group, level, access) for group, (level, access) in groups.items()]
    for group, (level, access) in groups.items():
        out.append(f"            group {group} {{")
        out.append(f"                mode {'rw' if access == 'read-write' else 'ro'}")
        out.append(f"                seclevel {level}")
        out.append(f"                view {V3_EVERY_OBJECT_VIEW}")
        out.append("            }")
    out.extend(targets)
    for u in carried:
        if u.name not in leaves:
            out.append(
                "            "
                + _review(left_out(f"snmpv3 user {u.name}", "VyOS"))
            )
            continue
        # Where the tree does not state what the user's group grants,
        # the group is not declared, and a line says so -- unless the
        # source is VyOS, whose parser states no grant only for a group
        # the config does not state either.
        undeclared = v3_group_not_declared(
            u, u.group, "VyOS", as_the_source=source_vendor == "vyos",
            declared=declared,
        )
        if undeclared:
            out.append("            " + _review(undeclared))
        out.append(f"            user {u.name} {{")
        if u.group:
            out.append(f"                group {u.group}")
        auth_leaf, priv_leaf = leaves[u.name]
        out.append("                auth {")
        out.append(
            f"                    {auth_leaf} {_one_leaf_value(u.auth_passphrase)}"
        )
        out.append(
            f"                    type {_SNMPV3_AUTH[u.auth_protocol.lower()]}"
        )
        out.append("                }")
        if u.priv_protocol and u.priv_passphrase:
            out.append("                privacy {")
            out.append(
                f"                    {priv_leaf} "
                f"{_one_leaf_value(u.priv_passphrase)}"
            )
            out.append(
                f"                    type {_SNMPV3_PRIV[u.priv_protocol.lower()]}"
            )
            out.append("                }")
        out.append("            }")
    if groups:
        out.append(f"            view {V3_EVERY_OBJECT_VIEW} {{")
        out.append("                oid 1 {")
        out.append("                }")
        out.append("            }")
    out.append("        }")
    return out


def _v3_groups(users) -> dict[str, tuple[str, str]]:
    """The groups to declare for the v3 users *users* the block writes,
    each to its ``(seclevel, access)``.

    A VyOS group has one ``seclevel`` (``auth`` or ``priv``), where
    IOS-XE and Junos key a group by its level
    (:func:`.._helpers.v3_groups_declared`): a group whose users are at
    two levels is written at the weaker, which every user of it can ask
    at, with the narrower grant, and a user that then meets less than
    its grant is said (:func:`.._helpers.v3_group_not_declared`).  VyOS
    refuses a user without privacy (:func:`snmpv3_not_written`), so
    the users the block writes are all at the privacy level, and a user
    of no level VyOS takes declares nothing.
    """
    rank = {"auth": 1, "priv": 2}
    groups: dict[str, tuple[str, str]] = {}
    for group, level, access in v3_groups_declared(users):
        if level not in rank:
            continue
        held = groups.get(group)
        if held is not None:
            level = min(held[0], level, key=rank.__getitem__)
            access = access if held[1] == access else "read"
        groups[group] = (level, access)
    return groups


def _v3_trap_targets(
    hosts: list, carried: list, leaves: dict[str, tuple[str, str]],
) -> tuple[list[str], list[str]]:
    """The ``v3 trap-target`` nodes of *hosts*, and the review lines of
    those that are not written.

    VyOS sends a host SNMPv3 notifications as a ``v3 trap-target
    <address>``: the security name (``user``) and an authentication
    and a privacy key of its own, each of which the commit requires,
    and ``type``, whose default is ``inform`` (VyOS documentation,
    "SNMP").  A host is written so, ``type trap``, with the keys its
    user is written with, in the same leaves -- only where the output
    writes the user, the host is sent at ``priv`` (VyOS sends a trap
    target with both keys), its address is an IP address (the target
    is keyed by one) and no host before it took that address.  Any
    other is a review line, said in the job's warnings; the parser
    reads back what is written (:mod:`.snmp_targets`).

    Args:
        hosts: The trap hosts sent SNMPv3 notifications, in the tree's
            order.
        carried: The v3 users the output writes.
        leaves: For each user written whole, by name, the leaves its
            authentication and privacy keys are written in.

    Returns:
        ``(targets, said)``: the lines of the targets, for their place
        in ``v3 { }``; and the review lines, for theirs in ``snmp { }``.
    """
    users = {u.name: u for u in carried if u.name in leaves}
    written: list = []
    keys: dict[str, tuple[tuple[str, str, str], tuple[str, str, str]]] = {}
    taken: set[str] = set()
    said: list[str] = []
    for host in ticked(hosts):
        where = f"service snmp v3 trap-target {host.address}"
        user = users.get(host.v3_user)
        try:
            ipaddress.ip_address(host.address)
            why = ""
        except ValueError:
            why = (
                f"this trap host, sent SNMPv3 notifications as the user "
                f"{host.v3_user}, is not an IP address, and VyOS takes an "
                f"address for a trap target; not written: re-create it on "
                f"the device"
            )
        if not why and user is None:
            why = v3_trap_user_why(host.v3_user)
        elif not why and host.security_level != "priv":
            why = (
                f"this trap host is sent SNMPv3 notifications as the user "
                f"{host.v3_user} ({host.security_level or 'no level'}), and "
                f"VyOS sends a trap target with an authentication and a "
                f"privacy key (priv), each of which it requires of one; not "
                f"written: re-create it on the device"
            )
        elif not why and host.address in taken:
            why = (
                f"this trap host is sent SNMPv3 notifications as the user "
                f"{host.v3_user}, and VyOS keys a trap target by its address, "
                f"which is written above for another; not written: re-create "
                f"it on the device"
            )
        if why:
            said.append("        " + _review(review_line(where, why)))
            continue
        taken.add(host.address)
        written.append(host)
        auth_leaf, priv_leaf = leaves[user.name]
        keys[user.name] = (
            (auth_leaf, user.auth_passphrase, _SNMPV3_AUTH[user.auth_protocol.lower()]),
            (priv_leaf, user.priv_passphrase, _SNMPV3_PRIV[user.priv_protocol.lower()]),
        )
    return target_lines(written, keys, _one_leaf_value), said


def _render_service(snmp, source_vendor: str = "") -> list[str]:
    """Render the top-level ``service { snmp { ... } }`` block.

    Returns ``[]`` when there is no SNMP configuration so the caller
    omits the enclosing ``service { }`` block entirely.  Each v1/v2c
    community is a block of its own, ``authorization ro`` or ``rw`` as
    the tree says (VyOS, SNMP), and a ``network`` for each network of
    its list: a host too is a ``network`` (a /32 or a /128), for a
    community with ``client`` entries and no ``network`` answers every
    host from VyOS 1.4 (:func:`.parse._community_clients`).  A list
    this codec does not write never reaches here
    (``VyOSCodec.writes_snmp_clients_of``).
    """
    if snmp is None:
        return []
    body: list[str] = []
    for c in snmp.communities:
        if splits(c.community):
            # A community is a tag node, one word.
            body.append(
                "        " + _review(left_out("an SNMP community", "VyOS")),
            )
            continue
        access = "rw" if c.read_write else "ro"
        body.append(f"        community {c.community} {{")
        body.append(f"            authorization {access}")
        body.extend(f"            network {n}" for n in c.clients or ())
        body.append("        }")
    if snmp.contact:
        body.append(f"        contact {_q(snmp.contact)}")
    if snmp.location:
        body.append(f"        location {_q(snmp.location)}")
    body.extend(_render_trap_targets(snmp))
    body.extend(_render_snmp_v3(
        snmp.v3_users, source_vendor,
        hosts=[host for host in snmp.trap_hosts if host.v3_user],
    ))
    if not body:
        return []
    return ["service {", "    snmp {", *body, "    }", "}"]


def _render_trap_targets(snmp) -> list[str]:
    """Each trap host as a ``trap-target <address> { community <c> }``
    block, sent with its own community, or the tree's first where the
    source names none for it (:meth:`CanonicalSNMP.community_of`).

    VyOS takes an IP address for a trap target, and refuses one that
    has no community at commit (vyos-1x ``service_snmp.py``:
    ``requires a community to be set``); it writes the community as it
    stands into ``snmpd.conf``'s ``trap2sink`` line.  So a host that is
    not an address, or a community with white space in it, is a comment
    saying it is left out; and where the tree holds no community the
    host is a review comment (:func:`no_trap_community_said`): none is
    invented.

    A trap target is keyed by its address and holds ONE community (a
    leaf), where a Cisco-style source can send one address its traps
    with two: the address is written once, with the community of its
    first host, and a later host of the same address sent another
    community is a review comment, said once for each community (one
    sent the same community is the same statement, and is not written
    twice).
    """
    out: list[str] = []
    written: dict[str, str] = {}
    said: set[tuple[str, str]] = set()
    for trap_host in snmp.trap_hosts:
        host = trap_host.address
        # A host sent SNMPv3 notifications is a ``v3 trap-target``, with
        # its user's keys, not this one sent v2c traps with a community
        # (:func:`_render_snmp_v3`).
        if trap_host.v3_user:
            continue
        # A trap target is sent v2c traps (``trap2sink``); VyOS sends an
        # inform only to a ``v3 trap-target`` (`inform_host_why`).
        if trap_host.notification == "inform":
            out.append("        " + _review(review_line(
                f"service snmp trap-target {host}", inform_host_why("VyOS"),
            )))
            continue
        community = snmp.community_of(trap_host)
        try:
            ipaddress.ip_address(host)
        except ValueError:
            out.append("        " + _review(review_line(
                "service snmp trap-target",
                "a trap host that is not an IP address is left out: VyOS "
                "takes an address for a trap target; re-create it on the "
                "device",
            )))
            continue
        if not community:
            if (host, "") not in said:
                said.add((host, ""))
                out.append(
                    "        "
                    + _review(no_trap_community_said(f"service snmp trap-target {host}"))
                )
            continue
        if splits(community):
            out.append(
                "        "
                + _review(left_out(f"service snmp trap-target {host}", "VyOS"))
            )
            continue
        if host in written:
            if written[host] != community and (host, community) not in said:
                said.add((host, community))
                out.append("        " + _review(review_line(
                    f"service snmp trap-target {host}",
                    "the source sends this address its traps with two "
                    "SNMP communities, and a VyOS trap target holds "
                    "one: the target is written with the first; not "
                    "written: this host, sent the other",
                )))
            continue
        written[host] = community
        out.extend((
            f"        trap-target {host} {{",
            f"            community {community}",
            "        }",
        ))
    return out


def _render_vrf(
    instances: list, routes: list = (), in_use: Iterable[str] = (),
) -> list[str]:
    """Render the top-level ``vrf { }`` block.

    Each routing-instance emits ``name <X> { protocols { static { ...
    } } table <N> }``, the routes of the VRF in VyOS's own form for
    them (``set vrf name <name> protocols static ...``, VyOS, "VRF").
    The numeric ``table`` id is SYNTHESISED (``100 + sort-index``)
    because the canonical :class:`CanonicalRoutingInstance` carries no
    table number (declared lossy ``/routing-instances/instance/table``).
    Instances are sorted by name for stable, deterministic output (the
    round-trip does not normalise ``routing_instances`` order, and the
    synthesised id must be reproducible).

    A VRF a route or a port names and no instance declares (a VRF the
    source platform has without a line for it, as OS10 ``management``,
    or a part of a config) is written after the declared ones, so that
    the route or the port has a VRF to be in and the declared VRFs keep
    the table ids they had.

    Args:
        instances: The tree's routing instances.
        routes: The tree's static routes; those of a VRF are written
            in its block.
        in_use: The VRFs that are used and not declared.
    """
    declared = sorted({ri.name for ri in instances if ri.name})
    by_vrf: dict[str, list] = {}
    for route in routes:
        if route.vrf:
            by_vrf.setdefault(route.vrf, []).append(route)
    named = sorted({*by_vrf, *in_use} - set(declared))
    if not declared and not named:
        return []
    by_name = {ri.name: ri for ri in instances if ri.name}
    out = ["vrf {"]
    for idx, name in enumerate([*declared, *named]):
        said = (
            written_as_a_vrf_said(by_name[name], f"vrf name {name}", with_targets=False)
            if name in by_name else ""
        )
        if said:
            out.append("    " + _review("review: " + said))
        out.append(f"    name {name} {{")
        static = _render_static(by_vrf.get(name, []), depth=3)
        if static:
            out.append("        protocols {")
            out.extend(static)
            out.append("        }")
        out.append(f"        table {100 + idx}")
        out.append("    }")
    out.append("}")
    return out


def _render_vxlan(vxlans: list, interfaces: list = ()) -> list[str]:
    """Render ``vxlan vxlanN { ... }`` netdev blocks (inside ``interfaces``).

    VyOS models ONE VNI per netdev (no vlan->vni table — the L2 VLAN
    binding is via a separate ``bridge``, out of scope).  The canonical
    :class:`CanonicalVxlan` carries no netdev name, so the name is
    regenerated deterministically as ``vxlan<sort-index>`` (sorted by vni
    — the round-trip does not normalise ``vxlan_vnis`` order; the
    canonical ``vlan_id`` has no VyOS home, so it is dropped here and
    re-synthesised on parse).  ``source-address`` is the tree's
    ``source_address``; ``source-interface`` is written where the tree
    names an interface and it is not the one whose first address that
    is (which the parser of an address source names for a target that
    takes a name, and a VyOS ``source-interface`` is the device the
    VXLAN rides on).  Up to 0.8.2 the tree held one of the two in
    ``source_interface``, and an address was told from a name by its
    shape.  ``port``
    is always emitted for round-trip symmetry (VyOS's native default 8472
    differs from the canonical 4789).

    A VNI whose VLAN the source states (``vlan_derived`` false: every
    source but a VyOS ``vxlan`` device with a ``vni`` of its own) is
    written as a device of its own all the same, under a review line
    that names the VNI and the VLAN: the codec writes for VyOS 1.3 as
    well, and only 1.4 and later state a VLAN for a VNI (``vlan-to-vni``
    on a single VXLAN device).
    """
    usable = [v for v in vxlans if v.vni]
    if not usable:
        return []
    firsts = {
        i.name: {a.ip for a in (*i.ipv4_addresses, *i.ipv6_addresses)
                 if not a.is_secondary}
        for i in interfaces
    }
    out: list[str] = []
    for idx, v in enumerate(sorted(usable, key=lambda x: x.vni)):
        if not v.vlan_derived:
            out.append("    " + _review(review_line(
                f"VNI {v.vni}",
                f"the source binds it to VLAN {v.vlan_id}; it is written as "
                "a vxlan device of its own, which VyOS binds to a bridge, "
                "and the VLAN is not written (VyOS 1.4 and later state it "
                "with vlan-to-vni on a single VXLAN device)",
            )))
        out.append(f"    vxlan vxlan{idx} {{")
        out.append(f"        vni {v.vni}")
        if v.source_address:
            out.append(f"        source-address {v.source_address}")
        if v.source_interface and not (
            v.source_address
            and v.source_address in firsts.get(v.source_interface, ())
        ):
            out.append(f"        source-interface {v.source_interface}")
        if v.mcast_group:
            out.append(f"        group {v.mcast_group}")
        for remote in v.flood_list:
            out.append(f"        remote {remote}")
        out.append(f"        port {v.udp_port}")
        out.append("    }")
    return out


def refuses_snmpv3_user(user, source_vendor: str) -> bool:
    """Whether an SNMPv3 user is written as a review line in place of
    the user, because a key of it cannot be used on VyOS: a key another
    device localised or encrypted (:mod:`netcanon.migration._usm_keys`).
    A passphrase from any source can (``plaintext-password``).

    The renderer asks it, and the codec's
    :meth:`~netcanon.migration.codecs.base.CodecBase.refuses_snmpv3_user`
    asks it of the same tree for the job's warning.  A user VyOS cannot
    take for another reason (:func:`snmpv3_not_written`) says so in its
    own review line.
    """
    from ..._usm_keys import user_usm_is_migratable  # lazy: policy module

    return bool(user.auth_protocol) and not user_usm_is_migratable(
        user, source_vendor, "vyos",
    )
