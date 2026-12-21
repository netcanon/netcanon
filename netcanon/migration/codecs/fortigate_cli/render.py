"""
FortiGate CLI renderer — canonical tree to FortiOS ``config / edit /
set / next / end`` text.

Extracted from ``codec.py`` during the parse/render split.  Public
surface (consumed by codec.py's ``render()`` method):

* :func:`render_intent` — one-shot render: ``CanonicalIntent`` in,
  FortiOS CLI string out.

The render emits blocks in the same order operator workflows expect
from a FortiOS export: ``system global`` → ``system dns`` →
``system ntp`` → ``system interface`` (including nested
``config ipv6`` for an interface's IPv6 settings and ``config vrrp /
edit N / set vrip / set priority / set preempt / set adv-interval /
set authentication / set status / next / end`` for **VRRP groups** on
the interface) → ``system snmp`` →
``system admin`` → ``user radius`` → ``system dhcp server`` →
``router static``.  Ordering is stable for diff-friendliness.  A
route of a VRF is a ``# review:`` line in ``router static``: the
output puts nothing in a VRF.
Multi-VIP cross-vendor sources and non-``vrrp`` modes (HSRP / CARP)
surface as ``# review:`` comments inside the interface edit body.

A VLAN is an interface (``set type vlan``), and its one label is the
interface's ``set alias``: the interface's own description where it
states one, and otherwise the VLAN's label
(``_vlan_labels.vlan_labels``: an IOS-XE ``name``, an OPNsense
``<descr>``), on an interface of the config and on one made for a
VLAN that has none.  Where the interface has a description of its
own, the VLAN's label is written in a ``# review:`` line beside it.

Defaults that FortiOS omits on export (e.g. ``set radius-port 1812``,
``set mtu 1500``) are NOT emitted here so our renders round-trip
against real exports — see comments inline for the specific
default-omission choices.

Shares IP-mask utilities (``_prefix_to_mask`` / ``_split_cidr``) and
the canonical→FortiGate LACP-mode map with :mod:`.parse` — those
live in the parse module and are imported here to avoid duplication.
VLAN-naming helpers (``_looks_like_vlan_iface``, ``_vlan_id_for``,
``_parent_for_vlan_iface``) come from :mod:`.vlan_heuristics`.

Empty-stub elision (Finding 8 in user_smoke_findings.md) mirrors the
Junos tiered policy: cross-vendor sources frequently leave empty
canonical-interface stubs after port-rename (OPNsense ``igc0`` WAN
with ``<ipaddr>dhcp</ipaddr>`` parses to a content-free
:class:`CanonicalInterface`).  We elide those when their NAME doesn't
match a FortiGate-native physical-port shape — preserving same-vendor
round-trip stability while suppressing foreign-vendor leaks.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any

from ..._bonds import ACTIVE_BACKUP
from ..._logins import format_remote_login_comment
from ..._one_value import ADDRESSES, left_out, one_value_tree, splits
from ..._radius_secrets import (
    FORTIOS_ENVELOPE,
    radius_secret_is_migratable,
    unwrap_native_secret,
)
from ..._radius_secrets import (
    format_review_comment as format_radius_review_comment,
)
from ..._roles import (
    below_admin,
    format_below_admin_comment,
    own_role,
    role_defined_line,
)
from ..._said import review, review_line
from ..._user_secrets import (
    classify_hash,
    format_empty_hash_comment,
    format_review_comment,
    holds_no_secret,
    is_migratable,
)
from ..._usm_keys import (
    PLAINTEXT,
    aes_key_fit,
    classify_usm_key,
    protocols_lacked,
    unstated_cipher,
    user_usm_is_migratable,
    user_usm_kind,
)
from ..._vlan_labels import vlan_labels
from ...canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalLAG,
    CanonicalLocalUser,
)
from ...canonical.transforms import is_every_vlan
from .._helpers import (
    TRAP_ONLY_RECORD,
    V3_NO_ACCESS,
    _is_link_local_v6,
    client_beside_an_address,
    inform_host_not_written,
    no_trap_community,
    one_mtu_written,
    trap_only_community,
    v3_grant_stated,
    v3_trap_user_not_written,
    vlan_carriers,
    vlan_ids_by_name,
)
from ..base import RenderError
from .dhcp_pools import render_pools
from .parse import (
    _CANONICAL_MODE_TO_FORTIGATE_LACP,
    RESOLVER_SLOTS,
    _prefix_to_mask,
    _split_cidr,
)
from .port_names import classify_port_name
from .snmp_notify import notify_line
from .vlan_heuristics import (
    VlanParents,
)
from .vlan_heuristics import (
    looks_like_vlan_iface as _looks_like_vlan_iface,
)
from .vlan_heuristics import (
    vlan_id_by_name as _vlan_id_by_name,
)

# RFC1918 private-IPv4 prefixes — used by the LAN-preference scorer
# in ``_parent_for_vlan_iface`` to spot canonical interfaces that
# look like the operator's LAN side (vs. the WAN, which is typically
# a public/DHCP-assigned address or no address at all).
_RFC1918_NETWORKS = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)

#: Beside the alias of a VLAN interface whose own description holds the
#: one label FortiOS has, the label the source gives the VLAN (the words
#: after ``# review:``).
_LABEL_NOT_WRITTEN_REVIEW = (
    "VLAN {vid} is called {label} in the source; FortiOS "
    "has one label for a VLAN interface, its alias, which holds the "
    "description the source gives the interface -- choose which to keep"
)


#: Each canonical SNMPv3 authentication protocol FortiOS has, as
#: ``set auth-proto`` names it: md5, sha (SHA-1), sha224, sha256, sha384
#: and sha512 (Fortinet, FortiOS CLI reference, ``config system snmp
#: user``).
_SNMPV3_AUTH = {
    "md5": "md5", "sha": "sha", "sha224": "sha224", "sha256": "sha256",
    "sha384": "sha384", "sha512": "sha512",
}

#: Each canonical SNMPv3 privacy protocol FortiOS has, as ``set
#: priv-proto`` names it: des, aes (AES-128), aes256, and aes256cisco,
#: the AES-256 "compatible with CISCO" (the same page): Cisco's method of
#: extending a key the hash is too short for, canonical ``aes256c``.
#: FortiOS has no AES-192 and no 3DES.
_SNMPV3_PRIV = {
    "des": "des", "aes": "aes", "aes128": "aes", "aes256": "aes256",
    "aes256c": "aes256cisco",
}


def snmpv3_protocols_lacked(user) -> list[str]:
    """Each protocol of an SNMPv3 *user* FortiOS has no value for
    (:func:`netcanon.migration._usm_keys.protocols_lacked`)."""
    return protocols_lacked(user, _SNMPV3_AUTH, _SNMPV3_PRIV)


def _accprofile(user: CanonicalLocalUser, source_vendor: str) -> str:
    """The admin profile *user* is given: ``super_admin`` for an
    administrator, a FortiGate's own profile below that, or ``""``."""
    if user.privilege_level >= 15:
        return "super_admin"
    return own_role(user, source_vendor, "fortigate_cli")


def _trusted_host_lines(user: CanonicalLocalUser) -> list[str]:
    """``set trusthost<N>`` and ``set ip6-trusthost<N>`` for the networks
    *user* may log in from; none for any host.

    Raises:
        RenderError: Where an entry is no network, or a family has more
            than the ten FortiOS holds.  The admin written without one
            the tree states could log in from hosts it could not.
    """
    lines: list[str] = []
    for version, family in ((4, "trusthost"), (6, "ip6-trusthost")):
        number = 0
        for entry in user.allowed_from:
            try:
                network = ipaddress.ip_network(entry, strict=False)
            except ValueError as exc:
                raise RenderError(
                    "fortigate_cli: a local user's allowed_from holds an "
                    "entry that is no network",
                    yang_path="/local-users/user/allowed-from",
                ) from exc
            if network.version != version:
                continue
            number += 1
            if number > 10:
                raise RenderError(
                    "fortigate_cli: a local user may log in from more than "
                    "ten networks of one family, and FortiOS holds ten",
                    yang_path="/local-users/user/allowed-from",
                )
            lines.append(
                f"set {family}{number} "
                + (str(network) if version == 6
                   else f"{network.network_address} {network.netmask}")
            )
    return lines


def _remote_admin(user: CanonicalLocalUser, source_vendor: str) -> list[str]:
    """The lines written for an admin whose login a remote server checks:
    a review line, and the admin's own statements, each a comment.

    None of them holds a password: the review line says that the source
    has one, a backup, and that it is not written.
    """
    login = user.remote_login
    lines = [f'edit "{_esc(user.name)}"', "    set remote-auth enable"]
    profile = _accprofile(user, source_vendor)
    if profile:
        lines.append(f'    set accprofile "{_esc(profile)}"')
    if login.any_member:
        lines.append("    set wildcard enable")
    if login.group:
        lines.append(f'    set remote-group "{_esc(login.group)}"')
    lines += [f"    {line}" for line in _trusted_host_lines(user)]
    lines.append("next")
    return [
        "    " + format_remote_login_comment(
            user, "hash", "FortiOS", lines_follow=True,
        ),
        *(f"    # {line}" for line in lines),
    ]


def _esc(value: str) -> str:
    """Escape a free-text value for a FortiOS ``"..."`` literal.

    FortiOS uses ``\\`` as the in-quote escape introducer, so a literal
    backslash is doubled and an embedded double-quote becomes ``\\"`` —
    otherwise the value closes the literal early (an operator
    description like ``Link "A"`` would break the ``edit`` body).  The
    parse side already unescapes via ``shlex.split(posix=True)``, so this
    is the render half of a symmetric pair.  Backslash first, then quote
    (order matters).  A no-op for the common quote-free / backslash-free
    case, keeping output tidy."""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _snmp_host_entries(
    trap_hosts: list[str], clients: list[str] | None,
) -> list[tuple[str, str, str]]:
    """The ``config hosts`` entries of a community record: its trap
    hosts, and the networks that may query it.

    One table holds both, by each entry's ``host-type``.  Where the
    tree lists who may query (``clients``), a trap host that may also
    query is ``any``, one that may not is ``trap``, and each other
    network ``query``.  Where it lists none (``None``: the source lets
    any host query), each trap host is ``any`` and the whole address
    space is a ``query`` entry: FortiOS answers only a manager within an
    entry (Fortinet, "SNMP access to FortiGate"), so without it such a
    community would answer its trap hosts alone, or no host at all.

    Returns:
        ``(address, mask, host-type)`` for each entry, trap hosts in the
        tree's order and then the other networks in the list's.
    """
    if clients is None:
        return [
            *((host, "255.255.255.255", "any") for host in trap_hosts),
            ("0.0.0.0", "0.0.0.0", "query"),
        ]
    rest = list(dict.fromkeys(clients))
    entries = []
    for host in trap_hosts:
        if f"{host}/32" in rest:
            rest.remove(f"{host}/32")
            entries.append((host, "255.255.255.255", "any"))
        else:
            entries.append((host, "255.255.255.255", "trap"))
    for client in rest:
        try:
            network = ipaddress.IPv4Network(client, strict=False)
        except ValueError:
            # Not a network: left out, which answers fewer hosts.
            continue
        entries.append((str(network.network_address), str(network.netmask), "query"))
    return entries


def _more_ipv4_lines(more: list[CanonicalIPv4Address]) -> list[str]:
    """The lines of an interface's edit for its IPv4 addresses past the
    first: ``config secondaryip``, which ``set secondary-IP enable`` turns
    on.  Empty where there are none."""
    if not more:
        return []
    lines = [
        "        set secondary-IP enable",
        "        config secondaryip",
    ]
    for number, address in enumerate(more, start=1):
        mask = _prefix_to_mask(address.prefix_length)
        lines += [
            f"            edit {number}",
            f"                set ip {address.ip} {mask}",
            "            next",
        ]
    lines.append("        end")
    return lines


def _ipv6_lines(iface: CanonicalInterface) -> list[str]:
    """The lines of an interface's edit for IPv6: its ``config ipv6``
    table, and a comment line for what the table does not take.

    FortiOS states an interface's IPv6 in that table (Fortinet, "IPv6
    quick start"; the CLI reference, ``config system interface``).  Up to
    0.8.1 the address and the mode were written in the edit itself, which
    holds no such setting.

    ``ip6-address`` is one address and each other is an entry of ``config
    ip6-extra-addr``, which takes one only where there is an
    ``ip6-address`` and the mode is ``static`` (Fortinet, "How to
    configure a secondary IPv6 address on an interface").  So the first
    is an address that is not link-local, where there is one; a DHCPv6
    client beside such an address is said and not written, as the IPv4
    client is; and a link-local address beside a DHCPv6 client is said:
    the FortiGate makes one of its own.  ``set secondary-IP enable``
    turns the further addresses of both families on, and is written here
    where no further IPv4 address wrote it.
    """
    where = f"interface {iface.name}"
    addresses = list(dict.fromkeys(
        f"{a.ip}/{a.prefix_length}" for a in iface.ipv6_addresses if a.ip
    ))
    link_local = [text for text in addresses if _is_link_local_v6(text)]
    routed = [text for text in addresses if not _is_link_local_v6(text)]
    said: list[str] = []
    table: list[str] = []
    client = iface.dhcp_client_v6
    if client == "dhcp6" and not routed:
        table.append("set ip6-mode dhcp")
        if link_local:
            said.append(review(
                f"the link-local address {', '.join(link_local)} is not "
                f"written beside `set ip6-mode dhcp`, which takes no "
                f"address of the config; the FortiGate makes a link-local "
                f"address of its own",
                where,
            ))
        link_local = []
    elif client == "dhcp6":
        said.append(review(
            client_beside_an_address("set ip6-mode dhcp"), where,
        ))
    elif client == "slaac":
        table.append("set autoconf enable")
    elif client:
        said.append(review(
            f"dhcp_client_v6={client} has no FortiOS equivalent", where,
        ))
    first, *more = [*routed, *link_local] or [""]
    if first:
        table.append(f"set ip6-address {first}")
    if more:
        table.append("config ip6-extra-addr")
        for text in more:
            table += [f"    edit {text}", "    next"]
        table.append("end")
    lines = [f"        # review: {text}" for text in said]
    if more and sum(1 for a in iface.ipv4_addresses if a.ip) < 2:
        lines.append("        set secondary-IP enable")
    if table:
        lines.append("        config ipv6")
        lines += [f"            {line}" for line in table]
        lines.append("        end")
    return lines


def _has_private_ipv4(iface: CanonicalInterface) -> bool:
    """Return True when *iface* has at least one RFC1918 IPv4
    address.  Used as a LAN-side signal in the VLAN-parent scorer."""
    for addr in iface.ipv4_addresses:
        try:
            ip = ipaddress.IPv4Address(addr.ip)
        except (ipaddress.AddressValueError, ValueError):
            continue
        for net in _RFC1918_NETWORKS:
            if ip in net:
                return True
    return False


def _port_index_for(name: str) -> int:
    """Extract the trailing numeric index from a port-shape name
    (e.g. ``port5`` -> 5, ``wan2`` -> 2, ``ixl0`` -> 0).  Returns 0
    when no trailing digits are present.  Used as a tiebreaker in the
    VLAN-parent scorer — higher port-index ports are slightly less
    likely to be the WAN (which conventionally lands on port1/wan1)."""
    m = re.search(r"(?<!\d)(\d+)$", name)
    return int(m.group(1)) if m else 0


#: Handed to :func:`_parent_for_vlan_iface` by a caller that has not
#: asked the scorer: the scorer is then asked there.
_NOT_SCORED: Any = object()


def _tag_of(
    iface: CanonicalInterface, ids_by_name: dict[str, int],
) -> int | None:
    """The 802.1Q tag a VLAN interface is written with.

    A routed sub-interface states its own (``dot1q_vlan``: IOS-XE
    ``encapsulation dot1Q 200`` under ``GigabitEthernet0/0/1.100``,
    Junos ``unit 100 vlan-id 200``), and its name says only which
    unit it is: read from the name, the tag was 100.  Any other
    interface's tag is what :func:`vlan_heuristics.vlan_id_for` reads
    from its name and the VLAN list -- here the list as a renderer
    reads it once (*ids_by_name*, from
    :func:`.._helpers.vlan_ids_by_name`): looked through for each
    VLAN interface, it cost the interfaces times the VLANs.
    """
    if iface.dot1q_vlan is not None:
        return iface.dot1q_vlan
    return _vlan_id_by_name(iface.name, ids_by_name)


def _port_of_unit(name: str) -> str | None:
    """The port a sub-interface is a unit of, by its name: what is
    before ``.<unit>`` (the translator sends a unit after its port as
    ``<port>.<unit>``), or ``None`` for a name with no unit in it."""
    port, dot, unit = name.rpartition(".")
    return port if dot and port and unit.isdigit() else None


#: What a VLAN interface with no parent is written with: a FortiOS VLAN
#: interface takes one, and no interface of the output can be it.
_NO_PARENT_REVIEW = (
    "VLAN {vid} has no parent -- no interface of "
    "this output can carry it (a loopback or a tunnel cannot); set "
    "the port it rides on"
)


def _no_parent_line(vid: int, name: str) -> str:
    """The review line of VLAN interface *name*, of VLAN *vid*, that no
    interface of the output can carry; a warning of the job as well
    (:func:`netcanon.migration._said.review`)."""
    return "        # review: " + review(
        _NO_PARENT_REVIEW.format(vid=vid), f"interface {name}",
    )

#: The interface types that carry no frames, so no VLAN rides on them.
_CARRIES_NO_FRAMES = frozenset({"ianaift:softwareLoopback", "ianaift:tunnel"})

#: The ``set type`` a loopback and a tunnel are written with.  A new
#: interface that states no type is a VLAN interface, which takes a
#: parent (``set interface``), so a loopback written with none is not
#: a loopback on a FortiGate.
_TYPE_LINE = {
    "ianaift:softwareLoopback": "loopback",
    "ianaift:tunnel": "tunnel",
}

#: What a tunnel interface is written with: FortiOS makes a tunnel
#: interface from the entry of the same name in ``config vpn ipsec
#: phase1-interface`` or ``config system gre-tunnel``, and this output
#: writes neither.
_TUNNEL_REVIEW = (
    'a tunnel interface; FortiOS makes it from the '
    '"config vpn ipsec phase1-interface" or "config system gre-tunnel" '
    'entry of the same name, which this output does not have'
)

#: The tunnels FortiOS adds of itself, one of each in every VDOM and
#: named for it (``ssl.root``): the SSL VPN's, the one NAT46 and NAT64
#: traffic is processed on, and (from 7.0.1) the one L2TP traffic is
#: carried on.  No entry of this output makes one, so none of them is
#: written with :data:`_TUNNEL_REVIEW`.
_TUNNELS_FORTIOS_ADDS = frozenset({"ssl", "naf", "l2t"})


def _fortios_adds_it(name: str) -> bool:
    """Whether *name* is a tunnel FortiOS adds of itself to a VDOM
    (``ssl.root``, ``naf.root``, ``l2t.<vdom>``)."""
    kind, dot, vdom = name.partition(".")
    return bool(dot and vdom) and "." not in vdom and kind.lower() in _TUNNELS_FORTIOS_ADDS


def _type_line(iface: CanonicalInterface) -> str | None:
    """The ``set type`` *iface* is written with when it is a loopback
    or a tunnel, or ``None``.

    By its type, which says what it is whatever its name (a FortiOS
    loopback can be called ``port1.5``); and, where the source parser
    gives no type at all (VyOS, OPNsense), by the name this output
    writes it under.
    """
    if iface.interface_type:
        return _TYPE_LINE.get(iface.interface_type)
    kind = classify_port_name(iface.name).kind
    return kind if kind in ("loopback", "tunnel") else None


def _may_carry_a_vlan(iface: CanonicalInterface) -> bool:
    """Whether a VLAN interface may be written on *iface*: not a
    routed sub-interface, whatever its name (an entry can give it one
    with no unit in it), and not a loopback or a tunnel, by its type
    or by the name this output writes it under.

    A loopback carries no frames and a tunnel carries no 802.1Q tag,
    so neither is a VLAN's parent.  Before this was asked, a loopback
    with a private address out-scored every trunk, and every VLAN of
    a fabric switch -- AOS-CX, EOS, NX-OS, IOS-XE, IOS XR, OS10 and
    Junos captures alike -- was written ``set interface "loopback0"``.
    """
    if iface.dot1q_vlan is not None:
        return False
    if iface.interface_type in _CARRIES_NO_FRAMES:
        return False
    return classify_port_name(iface.name).kind not in ("loopback", "tunnel")


def _is_management_port(iface: CanonicalInterface) -> bool:
    """Whether *iface* is written as a management port (``mgmt``,
    ``mgmt1``): the port a source's out-of-band ``mgmt0`` or
    ``mgmt1/1/1`` becomes."""
    return classify_port_name(iface.name).kind == "mgmt"


def _vlan_parents(deduped_ifaces: list[CanonicalInterface]) -> list[CanonicalInterface]:
    """What a VLAN interface may be written on when its parent is
    chosen, in the order the choice walks them: each interface
    :func:`_may_carry_a_vlan`, the management ports last.

    A management port is a VLAN's parent only where nothing else
    can be.  It has an address of its own on every switch, and the
    scorer ranked an address above a trunk, so before it was put last
    the data VLANs of NX-OS, OS10, IOS-XE, IOS XR and Junos switches
    were written on the port their out-of-band management came in
    on.
    """
    carriers = [i for i in deduped_ifaces if _may_carry_a_vlan(i)]
    return (
        [i for i in carriers if not _is_management_port(i)]
        + [i for i in carriers if _is_management_port(i)]
    )


def _scored_parent(deduped_ifaces: list[CanonicalInterface]) -> str | None:
    """The port the LAN-preference scorer makes the parent of a VLAN
    sub-interface, or ``None`` where no port has LAN evidence.

    Nothing in the score looks at the sub-interface, so the answer is
    the same for every one of an output.  It is worked out ONCE a
    render and handed to :func:`_parent_for_vlan_iface`.  Worked out
    there, every port was scored again for every VLAN interface --
    and asked again whether its trunk is a trunk of every VLAN, which
    reads a list of 4,094 ids.  A config of a thousand trunks that
    state no allowed list and a thousand VLAN interfaces took half a
    minute to render.

    Scoring scheme (per candidate):

    * ``+10`` — has a private RFC1918 IPv4 (192.168/16, 10/8, 172.16/12)
    * ``+5``  — has L2 trunk semantics (``trunk_allowed_vlans`` set)
    * ``-5``  — ``dhcp_client=True`` (likely the WAN)

    These are the *signal* components.  Between two candidates that
    tie on signal score, a trunk that NAMES its VLANs is looked for
    before a trunk of EVERY VLAN
    (:func:`...canonical.transforms.is_every_vlan`): a trunk that
    states no allowed list is a trunk of every VLAN on four platforms
    and has a list like any other, and an uplink of that kind is no
    better a parent than the port that lists the VLANs.  A candidate's
    port-index (trailing digits in the name) is layered in after that
    as a deterministic
    tiebreaker — when two candidates still tie, the higher
    port-index wins (WAN is conventionally on ``port1`` / ``wan1``,
    so a higher index is slightly less WAN-like).  Port-index is
    NEVER allowed to *create* a positive score on its own — that
    would silently change the legacy first-non-VLAN fallback
    behaviour for signal-free trees and break round-trip stability
    on existing tests.

    Returns:
        The name of the top-scoring port, or ``None`` when there is
        no candidate or NO candidate has any positive signal (signal
        score <= 0 on every iface).
    """
    candidates = [
        i for i in _vlan_parents(deduped_ifaces)
        if not _looks_like_vlan_iface(i.name)
        and i.interface_type != "ianaift:l3ipvlan"
    ]
    if not candidates:
        return None

    scored: list[tuple[int, int, int, int, int, int, str]] = []
    for idx, cand in enumerate(candidates):
        signal = 0
        if _has_private_ipv4(cand):
            signal += 10
        if cand.trunk_allowed_vlans:
            signal += 5
        if cand.dhcp_client:
            signal -= 5
        of_every_vlan = int(is_every_vlan(cand.trunk_allowed_vlans))
        port_idx = _port_index_for(cand.name)
        # Sort key (lowest first wins because we negate signal):
        #   1. management    (any other port before a management
        #                     port, whatever their signal)
        #   2. -signal       (highest signal first)
        #   3. of_every_vlan (a trunk that names its VLANs before a
        #                     trunk of every VLAN)
        #   4. -port_idx     (highest port-index first as tiebreaker)
        #   5. idx           (enumeration order — final deterministic
        #                     tiebreaker for byte-identity)
        scored.append(
            (int(_is_management_port(cand)), -signal, of_every_vlan,
             -port_idx, idx, signal, cand.name)
        )

    scored.sort()
    top = scored[0]
    # If the top candidate has zero or negative signal, no candidate
    # that is not a management port has positive LAN evidence: the
    # caller keeps the legacy first-non-VLAN fallback, over the same
    # order.
    if top[5] <= 0:
        return None
    return top[6]


def _carriers_here(
    tree: CanonicalIntent,
    vlan_parents: list[CanonicalInterface],
) -> dict[int, str]:
    """For each VLAN of *tree* that a port of this output carries, that
    port (:func:`.._helpers.vlan_carriers`): the parent of the VLAN's
    interface.  Only a port :func:`_vlan_parents` lists is one -- a
    LAG's block is written whether or not the tree has an interface
    for it, and a trunk has content, so neither is elided.
    """
    may = {i.name for i in vlan_parents}
    return {vid: name for vid, name in vlan_carriers(tree).items() if name in may}


def _parent_for_vlan_iface(
    name: str,
    deduped_ifaces: list[CanonicalInterface],
    scored: Any = _NOT_SCORED,
    carrier: str | None = None,
    parents: VlanParents | None = None,
) -> str | None:
    """Resolve the parent physical interface for a VLAN sub-interface
    with a deterministic LAN-preference scorer.

    Finding 21 (``user_smoke_findings.md``): the original
    :func:`vlan_heuristics.parent_for_vlan_iface` walks
    *deduped_ifaces* post-elision and picks the first non-VLAN match.
    With OPNsense source where ``igc0`` (WAN, DHCP-client) and
    ``port1`` (LAN, ixl0-renamed with a static RFC1918 address) both
    survive elision, the legacy iteration ordering picks WAN first —
    wrong.  The port the scorer picks (:func:`_scored_parent`) is the
    parent instead.

    When NO candidate has any positive signal (signal score <= 0 on
    every iface), fall back to
    :func:`vlan_heuristics.parent_for_vlan_iface` for byte-identity
    backward compatibility — pre-Finding-21 behaviour for canonical
    trees with bare-stub interfaces and no LAN/WAN discriminators
    (existing tests pin port1 over port2 in this state).

    The dotted-form fast path (``port1.10`` -> parent ``port1``) is
    delegated to the fallback's own reading of the list
    (:class:`vlan_heuristics.VlanParents`) so a single source of
    truth handles dotted-form parents.

    Where a port of the output carries the VLAN (*carrier*, from
    :func:`_carriers_here`), that port is the parent and the scorer is
    not asked: nothing in the score looks at the VLAN, and the port it
    picked could be a routed port, or a trunk the source does not list
    the VLAN on.

    Args:
        name: The VLAN sub-interface.
        deduped_ifaces: The interfaces of the output.
        scored: What :func:`_scored_parent` gave for *deduped_ifaces*.
            A renderer asks it once and hands it to every call; left
            out, it is asked here.
        carrier: The port of the output that carries the VLAN, or
            ``None`` where none does.
        parents: *deduped_ifaces* as the fallback reads it
            (:class:`vlan_heuristics.VlanParents`).  A renderer that
            asks for every VLAN interface makes it once and hands it
            to every call -- read again for each, the list cost the
            square of its length; left out, it is made here.

    Returns:
        The parent's name, or ``None`` when no parent candidate
        exists.
    """
    if parents is None:
        parents = VlanParents(deduped_ifaces)
    # Dotted-form fast path delegates to the fallback's reading.
    if "." in name:
        return parents.parent_for(name)
    if carrier is not None:
        return carrier
    if scored is _NOT_SCORED:
        scored = _scored_parent(deduped_ifaces)
    if scored is None:
        return parents.parent_for(name)
    return scored


def _build_vlan_children(
    tree: CanonicalIntent,
    deduped_ifaces: list[CanonicalInterface],
    scored: Any = _NOT_SCORED,
    carriers: dict[int, str] | None = None,
) -> list[dict]:
    """Build the VLAN-on-parent child interface list (Issue #6).

    For every canonical VLAN, synthesise a FortiOS-style child
    entry that the renderer emits inside ``config system interface``
    as ``edit "vlan<id>" / set type vlan / set vlanid <id> / set
    interface "<parent>" / set ip <addr> <mask>``, with each further
    address in ``config secondaryip``.

    Resolution rules:

    * **Parent** -- the LAG or the port that carries the VLAN
      (*carriers*, from :func:`_carriers_here`), where one does.
      Otherwise the first :class:`CanonicalLAG` on the tree (operators
      almost always trunk VLANs over a LAG); fall back to the first
      non-VLAN-shaped, non-empty-stub interface in *deduped_ifaces*
      if no LAG exists; ``None`` when neither candidate is available.
      Preferring an interface that carries L3 / L2 content over a
      bare WAN stub matters for OPNsense sources where the WAN is a
      DHCP-only ``igc0`` with no canonical content (Finding 6 in
      ``user_smoke_findings.md``); the bare stub gets elided by the
      caller before this function runs, so the fallback naturally
      lands on the LAN port.

    * **SVI IP** resolution order:
        1. ``CanonicalVlan.ipv4_addresses`` directly (Cisco-source
           parsers merge ``interface Vlan<N>`` IPs into the VLAN
           record; FortiGate-source round-trip carries the IP via
           the vlan child interface).
        2. Sibling interface whose VLAN id resolves to the same
           ``vlan.id``.  Covers cross-vendor sources where the SVI
           IP lives on a separate interface record:
            * Cisco-style ``Vlan<id>`` (already merged into
              ``vlan.ipv4_addresses`` by the cisco parser; this
              fallback covers paths that bypass that merge).
            * OPNsense-style ``vlan0.<id>`` dotted form (Finding 5
              in ``user_smoke_findings.md`` — opt1-opt5 zones store
              the SVI IP on a ``CanonicalInterface`` named after
              the OPNsense ``<vlanif>`` rather than merging into
              the VLAN record).
            * FortiGate-native ``vlan<id>`` from cross-vendor
              translation through :func:`format_port_identity`.

    *scored* is what :func:`_scored_parent` gave for *deduped_ifaces*,
    and *carriers* what :func:`_carriers_here` gave, from a caller
    that has asked them; left out, each is asked here.

    Returns a list of dicts with keys ``name``, ``vlanid``,
    ``parent``, ``addresses`` -- empty list when *tree.vlans* is
    empty.  Caller filters out names that already appear in
    *deduped_ifaces* (intra-vendor round-trip pre-emits them).
    """
    if not tree.vlans:
        return []

    if carriers is None:
        carriers = _carriers_here(tree, _vlan_parents(deduped_ifaces))
    parent_name = None
    if tree.lags:
        parent_name = tree.lags[0].name
    if parent_name is None:
        # Finding 21: route synthesised VLAN children through the
        # LAN-preference scorer so OPNsense-style sources where both
        # WAN (``igc0``, dhcp_client) and LAN (``port1``, RFC1918
        # static) survive elision anchor on the LAN.  The synthetic
        # child names are ``vlan<id>`` (no dot) so the scorer's
        # signal-based ranking applies — dotted-form fast path is
        # not relevant here.
        # Nor is a routed sub-interface, a loopback or a tunnel.
        parent_name = _parent_for_vlan_iface(
            "vlan", _vlan_parents(deduped_ifaces), scored,
        )

    iface_by_name = {i.name: i for i in deduped_ifaces}

    # Pre-build a {vlan_id -> first matching iface} index from the
    # canonical interface list.  Walking interfaces by ``_tag_of``
    # covers every cross-vendor SVI iface shape (Cisco ``Vlan11``,
    # OPNsense ``vlan0.10``, FortiGate-native ``vlan10`` after
    # rename) without per-shape special cases.
    iface_by_vlan_id: dict[int, CanonicalInterface] = {}
    vlan_ids = vlan_ids_by_name(tree.vlans)
    for cand in deduped_ifaces:
        # A unit of two tags is the interface of no VLAN of the switch.
        if not cand.ipv4_addresses or cand.dot1q_inner_vlan is not None:
            continue
        cand_vid = _tag_of(cand, vlan_ids)
        if cand_vid is not None and cand_vid not in iface_by_vlan_id:
            iface_by_vlan_id[cand_vid] = cand

    children = []
    for vlan in tree.vlans:
        # An address with a virtual gateway alone has no ``ip``, and is
        # no address FortiOS can be told.
        addresses = [a for a in vlan.ipv4_addresses if a.ip]
        if not vlan.ipv4_addresses:
            # Step 2a: Cisco/FortiGate-native exact-name lookup
            # (kept as fast-path for clarity even though the vlan-id
            # walk below would also catch these).
            for cand_name in (f"Vlan{vlan.id}", f"vlan{vlan.id}"):
                cand = iface_by_name.get(cand_name)
                if cand and cand.ipv4_addresses:
                    addresses = [a for a in cand.ipv4_addresses if a.ip]
                    break
            # Step 2b: walk by resolved vlan_id for foreign SVI
            # iface shapes (OPNsense ``vlan0.<id>`` etc.).
            if not addresses:
                cand = iface_by_vlan_id.get(vlan.id)
                if cand and cand.ipv4_addresses:
                    addresses = [a for a in cand.ipv4_addresses if a.ip]

        children.append({
            "name": f"vlan{vlan.id}",
            "vlanid": vlan.id,
            "parent": carriers.get(vlan.id, parent_name),
            "addresses": addresses,
        })
    return children


# FortiGate-native physical-port name shapes.  Used by the empty-
# stub elision predicate to decide whether a content-free canonical
# iface is "really there" (FortiOS-source intra-vendor round-trip
# shapes) and therefore needs the bare ``edit "<name>" / set status
# up / next`` block, vs. a cross-vendor leak (``igc0``, ``ge-0/0/0``)
# that should be suppressed entirely.  Mirrors the Junos tiered
# elision policy from ``juniper_junos/render.py`` (commit ``0fdf7e9``).
#
# Patterns:
#   * ``port<N>``                      -- generic FG-100F+ numbering
#   * ``port-<stack>-<module>-<port>`` -- multi-axis disambiguator
#                                         (Cisco c9300 source path)
#   * ``mgmt`` / ``mgmt<N>``           -- out-of-band management
#   * ``wan<N>`` / ``lan`` / ``lan<N>`` -- role-coded physical
#   * ``dmz<N>`` / ``ha<N>`` / ``modem<N>``
#   * ``internal`` / ``internal<N>``   -- hw-switch member / aggregate
#   * ``vlan<N>``                      -- vlan child interface
#   * ``loopback<N>``
#   * ``fortilink`` / ``fortilink<N>`` -- NPU-fastpath default
#   * ``a`` / ``b``                    -- FG-60F/61F bare letters
#   * ``ssl.root``                     -- SSL-VPN root tunnel
#   * ``gre<N>``                       -- GRE tunnel
_IS_FORTIGATE_PHYSICAL_PORT_RE = re.compile(
    r"^(?:"
    r"port(?:\d+|-\d+-\d+-\d+)"   # port1, port-1-1-1
    r"|mgmt\d*"
    r"|wan\d*"
    r"|lan\d*"
    r"|dmz\d*"
    r"|ha\d*"
    r"|modem\d*"
    r"|internal\d*"
    r"|vlan\d+"
    r"|loopback\d+"
    r"|fortilink\d*"
    r"|[ab]"
    r"|ssl\.root"
    r"|gre\d+"
    r")$",
    re.IGNORECASE,
)


def _iface_is_empty_stub(iface: CanonicalInterface) -> bool:
    """Return True when *iface* carries zero renderable canonical
    content (no IP, no description, no MTU override, no L2/LAG/VLAN
    state, no VRF binding) AND the source codec didn't bother
    populating ``interface_type`` (a strong signal of "foreign
    source that left the type empty because its grammar doesn't
    distinguish here" -- OPNsense parser is the canonical example).

    Such stubs leak across vendor boundaries: OPNsense's WAN
    ``<wan><if>igc0</if><ipaddr>dhcp</ipaddr></wan>`` parses to a
    bare canonical iface with ``enabled=True``, ``interface_type=""``
    and nothing else, because OPNsense's ``dhcp`` keyword isn't
    representable as a static :class:`CanonicalIPv4Address`.  After
    cross-vendor port rename the foreign name (``igc0``) survives
    verbatim because FortiGate has no role to map it to, producing
    ``edit "igc0" / set status up / next`` blocks in the output.
    These blocks are pure noise on the FortiGate side -- the operator
    wants the target's native WAN port (``port1`` / ``wan1``) instead.

    Any non-empty ``interface_type`` (L2 / L3 / LAG / loopback /
    tunnel / ethernetCsmacd / etc.) means the source codec made a
    deliberate choice about what this iface is, and intra-vendor
    round-trip stability requires us to preserve it -- e.g. FortiGate
    source ``ssl.root`` / ``l2t.root`` (``set type tunnel``) and
    ``default-mesh`` parse with a type and zero per-iface attrs;
    eliding them would silently drop the SD-WAN / SSL-VPN /
    wireless-mesh objects from a FortiGate -> FortiGate round-trip.
    """
    if iface.interface_type:
        return False
    return not (
        iface.description
        or iface.ipv4_addresses
        or iface.ipv6_addresses
        or one_mtu_written(iface) is not None
        or iface.switchport_mode
        or iface.access_vlan is not None
        or iface.trunk_allowed_vlans
        or iface.lag_member_of
        or iface.vrf
        or iface.dhcp_client
        or iface.dhcp_client_v6
        or (not iface.enabled)        # explicit shutdown is meaningful
    )


def _is_fortigate_native_name(name: str) -> bool:
    """Return True when *name* matches a FortiOS-native interface
    shape (physical port, mgmt, vlan child, loopback, tunnel).

    Used to decide whether a content-free interface should be
    preserved for round-trip stability (FortiGate-native names) or
    elided as a cross-vendor leak (foreign names like ``igc0``,
    ``ge-0/0/0``, ``ether1``).
    """
    return bool(_IS_FORTIGATE_PHYSICAL_PORT_RE.match(name))


#: What the review line for a resolver no slot of ``config system
#: dns`` takes says.  It names the kind and never the value.
_RESOLVER_NOT_TAKEN = (
    "the source gives a resolver that is no IPv4 or IPv6 "
    "address, or is the address FortiOS reads as none (0.0.0.0, ::); "
    "it is left out, re-create it on the device"
)

#: What the review line for the resolvers of a family after its two
#: slots says.
_RESOLVERS_PAST_TWO = (
    "the source gives more IPv{family} resolvers than the "
    "two FortiOS takes ({first}, {second}); those after the second are "
    "left out"
)

#: The review line for a source that asks an IPv6 resolver before an
#: IPv4 one: the slots do not keep that order, and no Fortinet page
#: found says which family FortiOS asks first.
_RESOLVER_ORDER = (
    "    # review: the source asks an IPv6 resolver before an IPv4 one; "
    "FortiOS keeps each family in slots of its own, and which family "
    "it asks first is not established"
)


def _resolver_lines(servers: list[str]) -> tuple[list[str], list[str]]:
    """The ``set`` lines of *servers* and the review lines for what is
    left out.  An IPv4 resolver goes in ``primary`` then ``secondary``,
    an IPv6 one in ``ip6-primary`` then ``ip6-secondary``; a third of a
    family, a value that is no address and the unspecified address
    (which the slot reads as none) are left out and said, each a warning
    of the job as well (:func:`netcanon.migration._said.review`).  The
    order of the families is a doubt, said in a line and not a
    warning: what FortiOS asks first is not established."""
    by_family: dict[int, list[str]] = {4: [], 6: []}
    order: list[int] = []
    not_taken = False
    for server in servers:
        try:
            address = ipaddress.ip_address(server)
        except ValueError:
            address = None
        if address is None or address.is_unspecified:
            not_taken = True
            continue
        by_family[address.version].append(server)
        order.append(address.version)
    said = (
        ["    # review: " + review(_RESOLVER_NOT_TAKEN, "config system dns")]
        if not_taken else []
    )
    lines: list[str] = []
    for family, slots in RESOLVER_SLOTS.items():
        taken = by_family[family]
        if len(taken) > len(slots):
            said.append("    # review: " + review(
                _RESOLVERS_PAST_TWO.format(
                    family=family, first=slots[0], second=slots[1],
                ),
                "config system dns",
            ))
        lines += [
            f"    set {slot} {server}"
            for slot, server in zip(slots, taken[:len(slots)], strict=False)
        ]
    if order != sorted(order):
        said.append(_RESOLVER_ORDER)
    return lines, said


def render_intent(tree: Any) -> str:  # noqa: C901
    """Render a :class:`CanonicalIntent` tree to FortiOS CLI text.

    Raises:
        RenderError: If *tree* is not a :class:`CanonicalIntent` (mock
            adapters produce other shapes).
    """
    if not isinstance(tree, CanonicalIntent):
        raise RenderError(
            "fortigate_cli: tree must be a CanonicalIntent.",
            yang_path="/",
        )

    # An address is never altered: one that is not one word is left out
    # and said (a static route whose gateway it is, whole).  Policy:
    # :mod:`netcanon.migration._one_value`.
    tree, one_value_said = one_value_tree(
        tree, "FortiOS", addresses=ADDRESSES,
    )

    out: list[str] = []
    out.append("#config-version=netcanon-translator")
    out += [f"# {said}" for said in one_value_said]

    # --- system global ---
    if tree.hostname or tree.timezone:
        out.append("config system global")
        if tree.hostname:
            out.append(f'    set hostname "{_esc(tree.hostname)}"')
        # A name of the tz database, as FortiOS 7.4.2 and later take it
        # (:mod:`netcanon.migration._time_zones`).
        if tree.timezone:
            out.append(f'    set timezone "{_esc(tree.timezone)}"')
        out.append("end")

    # --- system dns ---
    # ``set domain "<fqdn>"`` is the FortiOS-native domain-name
    # configuration form, sitting alongside the primary / secondary
    # resolver IPs inside ``config system dns``.  Single-domain
    # canonical (``CanonicalIntent.domain``) renders as a one-entry
    # ``set domain "<value>"`` line; FortiOS accepts a comma-
    # separated list for multi-domain DNS suffix search but the
    # canonical model only carries one (Finding 12 in
    # ``user_smoke_findings.md``).  Emit the ``config system dns``
    # block when EITHER DNS resolvers OR the domain are populated
    # so a domain-only OPNsense source (DNS resolution provided by
    # upstream WAN DHCP) still surfaces the FQDN suffix.
    # Reference: docs.fortinet.com/document/fortigate/7.6.6/cli-
    # reference/190194324/config-system-dns.
    #
    # Each resolver goes in a slot of its own address family
    # (:data:`parse.RESOLVER_SLOTS`), two a family; one that no slot
    # takes is left out under a review line that names no value.
    resolvers, resolvers_said = _resolver_lines(tree.dns_servers)
    if resolvers or resolvers_said or tree.domain:
        out.append("config system dns")
        out += resolvers_said
        out += resolvers
        if tree.domain:
            out.append(f'    set domain "{_esc(tree.domain)}"')
        out.append("end")

    # --- system ntp (nested subtable) ---
    if tree.ntp_servers:
        out.append("config system ntp")
        out.append("    set ntpsync enable")
        out.append("    config ntpserver")
        for idx, server in enumerate(tree.ntp_servers, start=1):
            out.append(f"        edit {idx}")
            out.append(f'            set server "{_esc(server)}"')
            out.append("        next")
        out.append("    end")
        out.append("end")

    # --- system interface ---
    # Build a quick lookup: which interface names are LAG aggregates?
    lag_by_name: dict[str, CanonicalLAG] = {
        lag.name: lag for lag in tree.lags
    }
    # Also: which names aren't in intent.interfaces but ARE LAGs
    # from intent.lags?  Synthesize interface edits for them so
    # the FortiOS config is self-consistent.
    existing_iface_names = {i.name for i in tree.interfaces}
    synthetic_lag_ifaces = [
        CanonicalInterface(
            name=lag.name,
            interface_type="ianaift:ieee8023adLag",
            enabled=True,
        )
        for lag in tree.lags
        if lag.name not in existing_iface_names
    ]
    all_ifaces = list(tree.interfaces) + synthetic_lag_ifaces

    # Render-time port-name collision guard (Issue #2 from
    # tests/fixtures/real/user_smoke_findings.md).  Belt-and-braces
    # alongside the multi-axis disambiguation in
    # :func:`port_names.format_port_identity`.  We dedup by emission
    # order -- first occurrence wins, later collisions get a
    # ``# port collision: ...`` comment instead of a duplicate
    # ``edit "..."`` block (which FortiOS rejects on commit).
    #
    # Empty-stub elision (Finding 8 in
    # tests/fixtures/real/user_smoke_findings.md) folds in here:
    # cross-vendor sources that leave content-free ifaces with
    # foreign names (OPNsense ``igc0`` WAN -> DHCP-only stub;
    # Junos-source ``ge-0/0/0`` mgmt-vrf shell) get suppressed
    # entirely.  FortiGate-native names (``port1``, ``mgmt``,
    # ``vlan10``) keep the bare ``edit "<name>" / set status ... /
    # next`` block for same-vendor round-trip stability.  The
    # predicate uses the tiered policy from Junos (commit
    # ``0fdf7e9``): empty AND not native -> elide.
    seen_iface_names = set()
    deduped_ifaces = []
    collision_comments = []
    for iface in all_ifaces:
        if iface.name in seen_iface_names:
            collision_comments.append(
                f"# port collision: {iface.name} already emitted earlier; "
                f"duplicate dropped -- review source names for unique mapping"
            )
            continue
        # Cross-vendor empty-stub leak (Finding 8): foreign-shaped
        # name with no canonical content -> elide so the rendered
        # output isn't polluted by the source vendor's port-naming
        # leaking through verbatim.
        if (
            _iface_is_empty_stub(iface)
            and not _is_fortigate_native_name(iface.name)
            and iface.name not in lag_by_name
        ):
            continue
        seen_iface_names.add(iface.name)
        deduped_ifaces.append(iface)

    # The parent the scorer gives a VLAN sub-interface: the same for
    # every one of them, so it is asked for once, here.
    scored_parent = _scored_parent(deduped_ifaces)
    # What a VLAN interface may ride on when the parent is chosen: no
    # routed sub-interface, whatever its name, no loopback and no
    # tunnel, and a management port last.  Made once, here.
    vlan_parents = _vlan_parents(deduped_ifaces)
    # That list as the fallback that chooses a VLAN interface's parent
    # reads it, and each VLAN's id by its name: read once, here, and
    # asked for every VLAN interface.
    vlan_parent_index = VlanParents(vlan_parents)
    vlan_ids = vlan_ids_by_name(tree.vlans)
    # The port that carries each VLAN, where one does: the parent of
    # its interface.  Made once, here.
    carriers = _carriers_here(tree, vlan_parents)

    # VLAN child interface synthesis (Issue #6).
    vlan_children = _build_vlan_children(
        tree, deduped_ifaces, scored_parent, carriers,
    )
    # A unit of two 802.1Q tags is a VLAN interface on the VLAN
    # interface of its port and outer tag: Fortinet, "QinQ 802.1Q in
    # 802.1Q", an interface ``set vlanid 100`` on ``port5`` and on it
    # one ``set interface "vlan-8021q"`` / ``set vlanid 200`` --
    # "supported for FortiGate VM models".  ``vlan-protocol`` is
    # ``8021q`` unless stated (FortiOS CLI reference, ``config system
    # interface``).  It is written after every interface of one tag,
    # which it can ride on, and where the output has no VLAN interface
    # of its outer tag on the port, one is written for it.  Up to 0.8.1
    # such a unit was a VLAN interface of its outer tag alone, which
    # takes that VLAN's frames; since then it was left out.
    deduped_ifaces.sort(key=lambda iface: iface.dot1q_inner_vlan is not None)
    existing_vlan_ids = set()
    for cand in deduped_ifaces:
        if cand.dot1q_inner_vlan is not None:
            # Its tags are its port's own, and no VLAN of the switch.
            continue
        vid = _tag_of(cand, vlan_ids)
        if vid is not None:
            existing_vlan_ids.add(vid)
    vlan_children = [
        v for v in vlan_children
        if v["name"] not in seen_iface_names
        and v["vlanid"] not in existing_vlan_ids
    ]

    if deduped_ifaces or vlan_children or collision_comments:
        out.append("config system interface")
        for c in collision_comments:
            out.append(f"    {c}")
        labels = vlan_labels(tree)
        # The VLAN interface written first on each (parent, VLAN id):
        # a FortiGate takes a VLAN id once on an interface (Fortinet,
        # "Rules about VLAN configuration and VDOM interface
        # assignment"), and the output says where it has it twice.
        first_on: dict[tuple[str, int], str] = {}
        # The names of this block's edits, a made one among them.
        taken_names = set(seen_iface_names) | {child["name"] for child in vlan_children}

        def outer_on(port: str, tag: int, unit: str, at: int) -> str:
            """The VLAN interface of *tag* on *port*: the one this output
            has, or one written now, at line *at*, named ``<port>.<tag>``
            (with a number after it where an interface has that name)."""
            outer = first_on.get((port, tag))
            if outer is not None:
                return outer
            outer = f"{port}.{tag}"
            count = 1
            while outer in taken_names:
                count += 1
                outer = f"{port}.{tag}_{count}"
            taken_names.add(outer)
            first_on[(port, tag)] = outer
            out[at:at] = [
                f'    edit "{_esc(outer)}"',
                f"        # {_esc(outer)}: the outer tag {tag} of "
                f"{_esc(unit)}, which has no interface of its own in the "
                f"source",
                "        set type vlan",
                "        set vlan-protocol 8021q",
                f"        set vlanid {tag}",
                f'        set interface "{_esc(port)}"',
                "    next",
            ]
            return outer

        for iface in deduped_ifaces:
            at = len(out)
            out.append(f'    edit "{_esc(iface.name)}"')
            # LAG aggregate marker takes precedence over VLAN.
            lag = lag_by_name.get(iface.name)
            # A routed sub-interface is a VLAN interface on its port
            # whatever its name: an entry can name it anything.
            is_sub = lag is None and iface.dot1q_vlan is not None
            # And a loopback or a tunnel is what its type says,
            # whatever its name: ``port1.5`` is a name.
            type_line = _type_line(iface) if lag is None else None
            is_vlan = lag is None and type_line is None and (
                iface.interface_type == "ianaift:l3ipvlan"
                or is_sub
                or _looks_like_vlan_iface(iface.name)
            )
            two_tags = is_sub and iface.dot1q_inner_vlan is not None
            vid = (
                iface.dot1q_inner_vlan if two_tags
                else _tag_of(iface, vlan_ids) if is_vlan else None
            )
            # The interface's own description, and otherwise the
            # VLAN's label: FortiOS has one for the two.  A
            # sub-interface's tag is its port's own, and a VLAN of
            # the switch with the same id is another thing.
            label = (
                labels.get(vid, "") if vid is not None and not is_sub
                else ""
            )
            alias = iface.description or (
                label if label != iface.name else ""
            )
            if alias:
                # FortiOS alias caps at 25 chars per spec.
                out.append(f'        set alias "{_esc(alias[:25])}"')
            if iface.description and label and label != iface.description:
                out.append("        # review: " + review(
                    _LABEL_NOT_WRITTEN_REVIEW.format(vid=vid, label=label),
                    f"interface {iface.name}",
                ))
            if lag is not None:
                # A bond whose peer needs no aggregate is a redundant
                # interface, one member at a time; any other LAG an
                # aggregate (netcanon.migration._bonds).
                redundant = lag.mode == ACTIVE_BACKUP
                out.append(
                    "        set type "
                    + ("redundant" if redundant else "aggregate")
                )
                if lag.members:
                    quoted = " ".join(
                        f'"{_esc(m)}"' for m in lag.members
                    )
                    out.append(f"        set member {quoted}")
                if not redundant:
                    out.append(
                        f"        set lacp-mode "
                        f"{_CANONICAL_MODE_TO_FORTIGATE_LACP.get(lag.mode, 'active')}"
                    )
            elif is_vlan:
                # VLAN identification can come from either signal —
                # canonical interface_type OR FortiGate-native
                # name convention.  Real configs name VLAN ifaces
                # freely (VL_100, DATA, etc.) so name alone isn't
                # sufficient.  ``vid`` was read above, for the alias.
                # The parent the config states, where this output has
                # it.  Otherwise one is chosen from the elided iface
                # list (post-stub-removal) so the fallback prefers a
                # real LAN port over a bare WAN stub like OPNsense's
                # ``igc0`` (Finding 6 in user_smoke_findings.md).  The
                # pre-elision tree still has ``igc0`` as its first
                # iface, which would incorrectly anchor every VLAN
                # child to the WAN.
                stated = iface.vlan_parent
                # A sub-interface rides on the port its name is a unit
                # of, whether or not this output has a block for that
                # port: a FortiGate's ports are on the device whatever
                # the config says of them.
                port = _port_of_unit(iface.name) if is_sub else None
                no_port = is_sub and port is None
                if stated and stated in seen_iface_names:
                    parent = stated
                elif port is not None:
                    parent = port
                elif no_port:
                    # An entry gave it a name with no port in it: the
                    # parent chosen for every VLAN, and a line that
                    # says so.
                    parent = _parent_for_vlan_iface(
                        "vlan", vlan_parents, scored_parent,
                        parents=vlan_parent_index,
                    )
                else:
                    parent = _parent_for_vlan_iface(
                        iface.name, vlan_parents, scored_parent,
                        carriers.get(vid) if vid is not None else None,
                        parents=vlan_parent_index,
                    )
                if two_tags and not parent:
                    # Nothing in this output to write either tag on: as
                    # a VLAN interface of its inner tag alone it would be
                    # read as that VLAN's interface.
                    out[at:] = ["    # " + review_line(
                        f"interface {iface.name} (inner tag {vid})",
                        f"two 802.1Q tags ({iface.dot1q_vlan}, then {vid}) "
                        f"whose name gives no port, and this output has no "
                        f"interface to write them on, so it is not written",
                    )]
                    continue
                # The port it is placed on: for a unit of two tags, the
                # port of its outer tag, which the parent then is.
                placed = parent
                if two_tags and parent and iface.dot1q_vlan is not None:
                    parent = outer_on(parent, iface.dot1q_vlan, iface.name, at)
                    # The output is the source's; the offload is a
                    # policy's, which no job writes, so this is a note
                    # and holds no job (Fortinet technical tip 200376:
                    # an NPU before the NP8 does not offload it).
                    out.append(
                        f"        # two 802.1Q tags ({iface.dot1q_vlan} on "
                        f"\"{_esc(placed)}\", then {vid}): Fortinet "
                        f"documents 802.1Q in 802.1Q for FortiGate VM "
                        f"models; where the NPU of a hardware FortiGate "
                        f"does not offload it, set auto-asic-offload "
                        f"disable on the policies that use it"
                    )
                if vid is not None:
                    out.append("        set type vlan")
                    out.append(f"        set vlanid {vid}")
                    where = f"interface {iface.name}"
                    if no_port and not stated:
                        tags = (
                            f"tags {iface.dot1q_vlan}, then {vid}" if two_tags
                            else f"tag {vid}"
                        )
                        out.append("        # review: " + review(
                            f"a routed sub-interface ({tags}) whose name "
                            f"gives no port; it is written on "
                            f"\"{_esc(placed)}\" -- move it to its port"
                            if parent else
                            f"a routed sub-interface ({tags}) whose name "
                            f"gives no port, and this output has none to "
                            f"write it on",
                            where,
                        ))
                    if stated and placed != stated:
                        out.append("        # review: " + review(
                            f"rides on \"{_esc(stated)}\" in the source, "
                            f"which is not in this output; the parent "
                            f"below was chosen"
                            if parent else
                            f"rides on \"{_esc(stated)}\" in the source, "
                            f"which is not in this output",
                            where,
                        ))
                    if parent:
                        first = first_on.setdefault((parent, vid), iface.name)
                        if first != iface.name:
                            out.append("        # review: " + review(
                                f"VLAN {vid} is on \"{_esc(parent)}\" "
                                f"already (\"{_esc(first)}\"); a FortiGate "
                                f"takes a VLAN id once on an interface",
                                where,
                            ))
                        out.append(
                            f'        set interface "{_esc(parent)}"'
                        )
                    elif not no_port and not stated:
                        out.append(_no_parent_line(vid, iface.name))
            elif type_line is not None:
                out.append(f"        set type {type_line}")
                if type_line == "tunnel" and not _fortios_adds_it(iface.name):
                    out.append("        # review: " + review(
                        _TUNNEL_REVIEW, f"interface {iface.name}",
                    ))
            # Only rows with a real IP can render as FortiOS ``set ip`` — a
            # VARP virtual-gateway anycast row carries ip='' +
            # virtual_gateway_address, and emitting ``set ip  <mask>`` is
            # invalid CLI.  The primary ``set ip`` line was previously taken
            # from ``ipv4_addresses[0]`` UNGUARDED, so an SVI whose first (or
            # only) address was VARP-only rendered the broken empty-IP line
            # (HEAD-review L1-6); apply the same predicate as the secondary
            # rows below and pick the first real address as the primary.
            # A row that has an address of its own AND a virtual gateway
            # beside it (Junos ``address X virtual-gateway-address Y``,
            # AOS-CX ``active-gateway``, NX-OS anycast) is the interface's
            # address: only the gateway has no FortiOS form, and the
            # validation report lists it.  Asked "has a gateway" as well,
            # every such interface came out with no address at all.
            real_addrs = [a for a in iface.ipv4_addresses if a.ip]
            if real_addrs:
                addr = real_addrs[0]
                mask = _prefix_to_mask(addr.prefix_length)
                out.append(f"        set ip {addr.ip} {mask}")
                out.append("        set mode static")
                # ``mode`` is one word, so the client is said.
                if iface.dhcp_client:
                    out.append("        # review: " + review(
                        client_beside_an_address("set mode dhcp"),
                        f"interface {iface.name}",
                    ))
                out += _more_ipv4_lines(real_addrs[1:])
            elif iface.dhcp_client:
                # Finding 20 (``user_smoke_findings.md``): foreign
                # DHCP-client interfaces (OPNsense ``<ipaddr>dhcp
                # </ipaddr>`` parsed to ``CanonicalInterface.dhcp_client
                # =True`` in commit ``c16d2c0``) need FortiOS's
                # ``set mode dhcp`` line so the WAN port is configured
                # as a DHCP client rather than a static-mode interface
                # with no IP.  Reference: docs.fortinet.com/document/
                # fortigate/7.6.6/cli-reference/190194324/config-
                # system-interface ``set mode {static | dhcp}``.
                # Mutual exclusion with the static branch is enforced
                # by the ``elif`` — when both are set on the canonical
                # tree (a contradictory state the schema technically
                # permits), the static path wins.  FortiOS treats the
                # explicit ``set ip`` as the dominant source so this
                # is the safe-deploy choice.
                out.append("        set mode dhcp")
            # One MTU here: the IP MTU where the tree states no
            # payload.
            mtu = one_mtu_written(iface)
            if mtu is not None:
                # FortiOS requires mtu-override enable before
                # set mtu has effect on physical ports.  Emit
                # both so the config is deployable.
                out.append("        set mtu-override enable")
                out.append(f"        set mtu {mtu}")
            if iface.enabled:
                out.append("        set status up")
            else:
                out.append("        set status down")
            # After the settings of the edit, as an export prints it.
            out += _ipv6_lines(iface)
            # VRRP groups (Wave B) — nested ``config vrrp / edit N ...
            # next / end`` block lives INSIDE the interface edit, after
            # the per-iface settings and BEFORE the closing ``next``.
            # Mirrors FortiOS's own export ordering so a parse-render-
            # parse round-trip is stable on real captures.  Indentation
            # is 8 spaces for the ``config vrrp`` line (one level deep
            # inside the iface body) and 12 spaces for the inner ``edit``
            # contents — matching the codec's existing 4-space-per-level
            # convention.
            #
            # ``mode`` discriminator handling: only ``"vrrp"`` (IETF
            # VRRPv2 / VRRPv3) round-trips into FortiOS.  HSRP / CARP
            # groups from cross-vendor sources surface as a comment-form
            # ``review:`` line per the shared hash-portability pattern
            # (``user_secrets.format_review_comment``).  An operator
            # migrating from Cisco HSRP to FortiGate must reauthor the
            # group with VRRP semantics — the wire protocols are not
            # interoperable.
            #
            # Multi-IP guard: FortiOS schema accepts a single ``set
            # vrip``.  Canonical ``virtual_ips`` can hold multiple
            # entries (IOS-XE repeated ``vrrp N ip X``, Junos
            # ``virtual-address [X Y Z]``).  We emit the first and
            # leave a ``! review:`` line naming the dropped tail so the
            # operator sees the loss explicitly rather than discovering
            # it at deploy time.
            if iface.vrrp_groups:
                out.append("        config vrrp")
                for group in iface.vrrp_groups:
                    if group.mode != "vrrp":
                        out.append("        # review: " + review(
                            f"vrrp_groups[{group.group_id}] mode="
                            f"{group.mode!r} has no FortiOS equivalent — "
                            f"VRRP is the only L3 redundancy protocol on "
                            f"FortiOS",
                            f"interface {iface.name}",
                        ))
                        continue
                    out.append(f"            edit {group.group_id}")
                    if group.virtual_ips:
                        out.append(
                            f"                set vrip {group.virtual_ips[0]}"
                        )
                        if len(group.virtual_ips) > 1:
                            extra = ", ".join(group.virtual_ips[1:])
                            out.append("                # review: " + review(
                                f"FortiOS accepts one vrip per group; "
                                f"additional virtual_ips dropped: {extra}",
                                f"interface {iface.name}, vrrp "
                                f"{group.group_id}",
                            ))
                    if group.virtual_ipv6s:
                        out.append(
                            f"                set vrip6 "
                            f"{group.virtual_ipv6s[0]}"
                        )
                        # ``set version 3`` is FortiOS's VRRPv3 enabler
                        # — required when vrip6 is set.  VRRPv2 is IPv4-
                        # only by spec; presence of vrip6 implies v3.
                        out.append("                set version 3")
                    if group.priority != 100:
                        out.append(
                            f"                set priority {group.priority}"
                        )
                    # FortiOS preempt default is ``enable``; emit only
                    # when the canonical diverges from the FortiOS default
                    # so round-trip output stays minimal.
                    if not group.preempt:
                        out.append("                set preempt disable")
                    if group.advertisement_interval != 1:
                        out.append(
                            f"                set adv-interval "
                            f"{group.advertisement_interval}"
                        )
                    if group.authentication.startswith("plain:"):
                        out.append(
                            f'                set authentication '
                            f'"{_esc(group.authentication[6:])}"'
                        )
                    if group.track_interfaces:
                        # FortiOS's VRRP watches the route to a
                        # destination ADDRESS (``set vrdst``; Fortinet,
                        # "Using a Second Destination IP (VRDST)"), not
                        # an interface.  Up to 0.8.1 the first tracked
                        # interface was written there as if it were one.
                        out.append("                # review: " + review(
                            "FortiOS's VRRP watches a destination's route "
                            "(set vrdst), not an interface; the tracking "
                            "of " + ", ".join(group.track_interfaces)
                            + " is not written",
                            f"interface {iface.name}, vrrp {group.group_id}",
                        ))
                    out.append("                set status enable")
                    out.append("            next")
                out.append("        end")
            out.append("    next")

        # VLAN child interface emit (Issue #6).
        for child in vlan_children:
            out.append(f'    edit "{_esc(child["name"])}"')
            label = labels.get(child["vlanid"], "")
            if label and label != child["name"]:
                out.append(f'        set alias "{_esc(label[:25])}"')
            out.append("        set type vlan")
            out.append(f'        set vlanid {child["vlanid"]}')
            if child.get("parent"):
                out.append(
                    f'        set interface "{_esc(child["parent"])}"'
                )
            else:
                out.append(_no_parent_line(child["vlanid"], child["name"]))
            if child["addresses"]:
                first, *more = child["addresses"]
                mask = _prefix_to_mask(first.prefix_length)
                out.append(f"        set ip {first.ip} {mask}")
                out.append("        set mode static")
                out += _more_ipv4_lines(more)
            out.append("    next")
        out.append("end")

    # --- system snmp (Tier 2) ---
    if tree.snmp is not None and (
        tree.snmp.communities or tree.snmp.location
        or tree.snmp.contact or tree.snmp.trap_hosts
        or tree.snmp.v3_users
    ):
        out.append("config system snmp sysinfo")
        out.append("    set status enable")
        if tree.snmp.location:
            out.append(f'    set location "{_esc(tree.snmp.location)}"')
        if tree.snmp.contact:
            out.append(f'    set contact-info "{_esc(tree.snmp.contact)}"')
        out.append("end")
        # FortiOS nests trap targets inside ``config system snmp
        # community / config hosts`` — there is no top-level "trap
        # destinations" surface independent of a community record.  When
        # the canonical tree carries trap_hosts but no community (e.g.
        # cross-vendor sources where SNMPv3 is the primary monitoring
        # path and v2c is suppressed), each host is a review line: a
        # community record lets its hosts QUERY the device with its name
        # (``query-v1-status`` / ``query-v2c-status`` are ``enable`` by
        # default), so a ``public`` record made up for them is a read
        # credential the source never had (`no_trap_community`).
        #
        # Each community is a record of its own, and each trap host is
        # under the record of its own community (the first, where the
        # source names none for it).  A host whose community is no
        # record's is a review line too: a record made for it would
        # answer queries with a string the source only sent
        # (`trap_only_community`).  FortiOS SNMP is read-only, so a
        # community the source let write is written read-only, with a
        # comment line.
        record_of: dict[str, int] = {}
        for number, c in enumerate(tree.snmp.communities, start=1):
            record_of.setdefault(c.community, number)
        hosts_of: dict[int, list[str]] = {}
        # Each host sent SNMPv3 notifications, by its user: it is a
        # ``notify-hosts`` address of the user's own entry, written below
        # with the user (:mod:`.snmp_notify`), and never a v2c host.
        notify_of: dict[str, list] = {}
        v3_hosts: list = []
        for host in tree.snmp.trap_hosts:
            if host.v3_user:
                v3_hosts.append(host)
                notify_of.setdefault(host.v3_user, []).append(host)
                continue
            # FortiOS sends a community's hosts traps, and has no
            # inform (`inform_host_why`).
            if host.notification == "inform":
                out.append(inform_host_not_written(
                    "#", f"snmp trap host {host.address}", "FortiOS",
                ))
                continue
            community = tree.snmp.community_of(host)
            if not community:
                out.append(no_trap_community(
                    "#", f"snmp trap host {host.address}",
                ))
            elif community not in record_of:
                out.append(trap_only_community(
                    "#", f"snmp trap host {host.address}", TRAP_ONLY_RECORD,
                ))
            else:
                hosts_of.setdefault(record_of[community], []).append(
                    host.address,
                )
        if tree.snmp.communities:
            out.append("config system snmp community")
            for number, c in enumerate(tree.snmp.communities, start=1):
                out.append(f"    edit {number}")
                out.append(f'        set name "{_esc(c.community)}"')
                if c.read_write:
                    out.append("        # review: " + review(
                        "a read-write SNMP community on the source; "
                        "FortiOS SNMP is read-only, so it is written "
                        "read-only",
                        f"snmp community {number}",
                    ))
                entries = _snmp_host_entries(hosts_of.get(number, []), c.clients)
                if entries:
                    out.append("        config hosts")
                    for idx, (address, mask, kind) in enumerate(entries, start=1):
                        out.append(f"            edit {idx}")
                        out.append(f'                set ip "{address} {mask}"')
                        if kind != "any":
                            out.append(f"                set host-type {kind}")
                        out.append("            next")
                    out.append("        end")
                out.append("    next")
            out.append("end")
        # SNMPv3 users.  security-level derives from auth/priv
        # presence (noAuthNoPriv / auth-no-priv / auth-priv — the
        # three FortiOS-accepted values).  Each protocol is written as
        # FortiOS names it (``_SNMPV3_AUTH`` / ``_SNMPV3_PRIV``); a user
        # of one FortiOS has not -- AES-192, 3DES -- is a review line in
        # place of the user.  3DES was written ``aes`` and AES-192
        # ``aes192``, a value FortiOS does not take.
        if tree.snmp.v3_users:
            out.append("config system snmp user")
            for u in tree.snmp.v3_users:
                # ⚠️ `set auth-pwd "ENC <v>"` CLAIMS the value is encrypted
                # under THIS FortiGate's key -- true only of a value this
                # device produced.  The render added that prefix to whatever it
                # was handed, so another agent's key was installed as if
                # FortiOS had encrypted it (it authenticates nobody) and a
                # genuine passphrase was labelled as an encrypted blob.  A
                # portable passphrase is emitted WITHOUT the prefix, which is
                # how an operator types one and FortiOS encrypts it on save.
                # Policy: :mod:`netcanon.migration._usm_keys`.
                if refuses_snmpv3_user(u, tree.source_vendor):
                    kind = user_usm_kind(u, tree.source_vendor)
                    out.append(
                        f"# snmpv3 user {u.name} -- review: a {kind} USM key "
                        f"belongs to the source agent, so FortiOS cannot "
                        f"re-use it; re-create this user and re-key it on the "
                        f"target"
                    )
                    continue
                # A privacy key that names no cipher is said in place of
                # the user: written with another cipher, or with none, it
                # is not the user the source holds.
                said = unstated_cipher(u, tree.source_vendor, "fortigate_cli")
                if said:
                    out.append("# " + said)
                    continue
                lacked = snmpv3_protocols_lacked(u)
                if lacked:
                    out.append("# " + review_line(
                        f"snmpv3 user {u.name}",
                        f"FortiOS has no {' and no '.join(lacked)}, and a "
                        f"user written with another would not match its "
                        f"manager; re-create this user on the target",
                    ))
                    continue
                # AES-256 with a hash too short for the key: FortiOS has
                # ``aes256cisco`` for Cisco's method of extending it and
                # ``aes256`` for another; the source's method picks one.
                fit = aes_key_fit(u, tree.source_vendor, "fortigate_cli", "FortiOS")
                if fit.refused:
                    out.append("# " + fit.refused)
                    continue
                if fit.doubted:
                    out.append("# " + fit.doubted)
                # What the source's group grants the user.  FortiOS has no
                # group: a user answers queries (``queries`` is ``enable`` by
                # default), and FortiGate SNMP is read-only (Fortinet,
                # "SNMP").  A group that reads is written as the user is; one
                # that could write, or grants no access, or a grant the tree
                # does not state, is said -- except between two FortiOS
                # configs, whose parser states no grant.
                if u.group_access == "read-write":
                    out.append("# " + review_line(
                        f"snmpv3 user {u.name}",
                        "the source's group grants it write access, and "
                        "FortiGate SNMP is read-only, so this user can only "
                        "read; check what its manager sets",
                    ))
                elif (
                    not v3_grant_stated(u)
                    and tree.source_vendor not in ("fortigate", "fortigate_cli")
                ):
                    out.append("# " + review_line(
                        f"snmpv3 user {u.name}",
                        (
                            "the source's group grants it no access"
                            if u.group_access == V3_NO_ACCESS else
                            "the source states no grant of its group that "
                            "the tree can carry"
                        )
                        + ", and FortiOS lets this user query as any user "
                        "may; check what it may read",
                    ))
                out.append(f'    edit "{_esc(u.name)}"')
                if u.auth_protocol and u.priv_protocol:
                    out.append("        set security-level auth-priv")
                elif u.auth_protocol:
                    out.append("        set security-level auth-no-priv")
                else:
                    out.append("        set security-level no-auth-no-priv")
                if u.auth_protocol:
                    fg_auth = _SNMPV3_AUTH[u.auth_protocol.lower()]
                    out.append(f"        set auth-proto {fg_auth}")
                    if u.auth_passphrase:
                        # Preserve operator-supplied hash verbatim.
                        # Source-joined ``ENC <hash>`` round-trips as-is;
                        # cross-vendor hashes get an ENC prefix.
                        # Only claim FortiOS encryption when the value
                        # really is this device's blob; a portable passphrase
                        # goes in bare for FortiOS to encrypt on save.
                        val = u.auth_passphrase
                        if val.startswith("ENC ") or classify_usm_key(
                            val, tree.source_vendor, u.auth_kind,
                        ) == PLAINTEXT:
                            out.append(
                                f'        set auth-pwd "{_esc(val)}"'
                            )
                        else:
                            out.append(
                                f'        set auth-pwd "ENC {_esc(val)}"'
                            )
                if u.priv_protocol:
                    fg_priv = _SNMPV3_PRIV[fit.protocol]
                    out.append(f"        set priv-proto {fg_priv}")
                    if u.priv_passphrase:
                        val = u.priv_passphrase
                        if val.startswith("ENC ") or classify_usm_key(
                            val, tree.source_vendor, u.priv_kind,
                        ) == PLAINTEXT:
                            out.append(
                                f'        set priv-pwd "{_esc(val)}"'
                            )
                        else:
                            out.append(
                                f'        set priv-pwd "ENC {_esc(val)}"'
                            )
                # The hosts the user sends notifications to, at its own
                # level (:func:`.snmp_notify.notify_line`).
                line, said = notify_line(
                    u.name,
                    "priv" if u.auth_protocol and u.priv_protocol
                    else "auth" if u.auth_protocol else "noauth",
                    notify_of.pop(u.name, []),
                )
                out.extend("        # " + why for why in said)
                if line:
                    out.append(line)
                out.append("    next")
            out.append("end")
        # A host whose user is not written here: a comment, said.
        for host in v3_hosts:
            if host.v3_user in notify_of:
                out.append(v3_trap_user_not_written(
                    "#", f"snmp user {host.v3_user} notify-hosts {host.address}",
                    host.v3_user,
                ))

    # --- system admin (Tier 2 local users) ---
    if tree.local_users:
        out.append("config system admin")
        defined = frozenset(tree.roles_defined)
        for user in tree.local_users:
            # An admin whose login a remote server checks is a comment,
            # its own lines included.  The group they name is not in this
            # output: written live, the ``set remote-group`` line fails,
            # and whether FortiOS then keeps the account as a local one,
            # the backup password its everyday one, is not established
            # (:mod:`netcanon.migration._logins`).
            if user.remote_login is not None:
                out.extend(_remote_admin(user, tree.source_vendor))
                continue
            # An admin the source gives no password is a review line: an
            # admin with no ``set password`` has a blank one.
            if holds_no_secret(user.hashed_password):
                out.append("    " + format_empty_hash_comment(
                    user.name, comment_syntax="hash",
                    target_label="FortiOS",
                ))
                continue
            # A secret FortiOS cannot take drops the WHOLE account: an
            # admin written without its password is an admin with none
            # (the review line used to sit inside the ``edit``, with the
            # access profile after it).
            if user.hashed_password and not is_migratable(
                user.hashed_password, "fortigate_cli",
            ):
                algorithm, _payload = classify_hash(user.hashed_password)
                out.append("    " + format_review_comment(
                    user.name, algorithm, comment_syntax="hash",
                    target_label="FortiOS",
                ))
                continue
            # An account below an administrator keeps the profile a
            # FortiGate gave it, and is otherwise a review line:
            # FortiOS documents no built-in profile below super_admin,
            # and the other one, prof_admin, can change the
            # configuration.  Up to 2026-11 such an account was
            # written with another platform's role as its profile, or
            # with prof_admin.  :mod:`netcanon.migration._roles`.
            if below_admin(user, tree.source_vendor, "fortigate_cli"):
                out.append("    " + format_below_admin_comment(
                    user, "fortigate_cli", comment_syntax="hash",
                ))
                continue
            # This device's own blob is written bare, so one that holds
            # white space is not one value; the account is left out whole
            # rather than written with no password.
            if user.hashed_password:
                algorithm, payload = classify_hash(user.hashed_password)
                if (
                    algorithm == "fortios" and payload.startswith("ENC ")
                    and splits(payload[4:])
                ):
                    out.append(
                        "    # " + left_out(f"admin {user.name}", "FortiOS")
                    )
                    continue
            # A profile the source config defines is not in this
            # output: a comment line for the operator says so above
            # the admin (:func:`role_defined_line`).  An administrator
            # is written super_admin, whatever it names.
            note = user.privilege_level < 15 and role_defined_line(
                user, tree.source_vendor, defined, "fortigate_cli", "hash",
            )
            if note:
                out.append("    " + note)
            out.append(f'    edit "{_esc(user.name)}"')
            # Hash-portability gate (Issue #1a from
            # tests/fixtures/real/user_smoke_findings.md).  Foreign
            # hashes (Cisco type-5/7/8/9, Arista sha512, OPNsense
            # bcrypt) are NOT consumable by FortiOS's ``set password
            # ENC <blob>`` -- that ENC blob has FortiOS-internal key
            # semantics, NOT a generic "any hash" wrapper.  Before
            # the fix the renderer leaked the literal source hash on
            # the wire (e.g. ``set password ENC 9 $9$...``) which
            # FortiOS would either reject at commit time or, worse,
            # parse as garbage.  Now we consult the shared
            # :mod:`netcanon.migration._user_secrets` policy and
            # emit a comment-form ``review:`` line instead (above,
            # in place of the account), naming the source algorithm so
            # the operator knows exactly which user to reset.  Native
            # fortigate hashes tagged ``fortios:<blob>`` still pass
            # through unchanged.
            if user.hashed_password:
                # This FortiGate's own ``ENC <blob>`` goes back as the
                # device printed it.  Anything else that passed the gate
                # is a password as it was TYPED, and is written as one
                # quoted value for FortiOS to encrypt on save: under
                # ``ENC`` it would be read as a blob it is not (and a
                # typed password with a space was two words).
                algorithm, payload = classify_hash(user.hashed_password)
                if algorithm == "fortios" and payload.startswith("ENC "):
                    out.append(f"        set password {payload}")
                else:
                    out.append(f'        set password "{_esc(payload)}"')
            # An administrator is super_admin; any other account here
            # names a profile of a FortiGate (below_admin, above).
            accprofile = _accprofile(user, tree.source_vendor)
            out.append(f'        set accprofile "{_esc(accprofile)}"')
            out.extend(f"        {line}" for line in _trusted_host_lines(user))
            out.append("    next")
        out.append("end")

    # --- user radius (Tier 2 RADIUS servers) ---
    if tree.radius_servers:
        out.append("config user radius")
        for idx, server in enumerate(tree.radius_servers, start=1):
            out.append(f'    edit "radius-{idx}"')
            out.append(f'        set server "{_esc(server.host)}"')
            # (#482) The two fallback branches here used to stamp ``ENC``
            # onto whatever arrived — a bare plaintext secret from Aruba
            # or OPNsense became ``set secret ENC <plaintext>``, and any
            # other envelope had its tag stripped and the payload
            # relabelled as FortiGate ciphertext.  Both asserted a
            # provenance the value never had, which is the same
            # fail-open the Hard Rules close on user passwords and USM
            # keys: never let a tag decide the algorithm when the tag
            # cannot be trusted.
            #
            # Now: the ``fortios:`` envelope round-trips natively (this
            # is the reference same-vendor path), a plaintext secret is
            # emitted WITHOUT the ENC marker so FortiOS stores it as
            # typed, and anything else is refused.  The envelope is
            # unwrapped only where the shared policy has cleared the
            # value: one that arrives from another platform's config is
            # not FortiOS's own, whatever it begins with.  The codec asks
            # the same question for the job's warning
            # (``CodecBase.refuses_radius_secret``).
            if server.key:
                if radius_secret_is_migratable(
                    server.key, tree.source_vendor, "fortigate_cli",
                ):
                    secret = unwrap_native_secret(server.key)
                    if server.key.startswith(FORTIOS_ENVELOPE):
                        # ``ENC <blob>``, as this FortiGate printed it.
                        out.append(f"        set secret {secret}")
                    else:
                        # A secret as typed is one value between quotes,
                        # with FortiOS's escape, like every other.
                        out.append(f'        set secret "{_esc(secret)}"')
                else:
                    out.append(
                        "    "
                        + format_radius_review_comment(
                            server.host,
                            comment_syntax="hash",
                            target_label="FortiGate",
                            secret=server.key,
                        )
                    )
            if server.auth_port and server.auth_port != 1812:
                out.append(f"        set radius-port {server.auth_port}")
            out.append("    next")
        out.append("end")

    # --- system dhcp server (Tier 2 DHCP pools) ---
    # Written by the module that reads them, which gives the job a
    # warning for each review line (``FortiGateCLICodec.render_warnings``).
    out.extend(render_pools(tree.dhcp_servers, tree.interfaces, _esc)[0])

    # --- router static (IPv4) / router static6 (IPv6) ---
    # FortiOS keeps IPv4 and IPv6 static routes in SEPARATE stanzas:
    # ``config router static`` uses ``set dst <ip> <mask>`` (dotted mask),
    # while ``config router static6`` uses ``set dst <prefix>/<len>`` (no
    # mask).  Forcing a v6 destination through the v4 mask path raised
    # RenderError on the >32 prefix length.
    v4_routes = [r for r in tree.static_routes if ":" not in (r.destination or "")]
    v6_routes = [r for r in tree.static_routes if ":" in (r.destination or "")]

    def _emit_route_body(route: object, v6: bool) -> None:
        if v6:
            out.append(f"        set dst {route.destination}")
        else:
            dst_ip, dst_prefix = _split_cidr(route.destination)
            out.append(f"        set dst {dst_ip} {_prefix_to_mask(dst_prefix)}")
        if route.discards:
            # The route that discards: ``set blackhole enable``, with
            # no device or gateway, as Fortinet's administration guide
            # gives one.  Up to 0.8.1 it was ``set device "Null0"``,
            # an interface a FortiGate does not have.
            out.append("        set blackhole enable")
        else:
            if route.gateway:
                out.append(f"        set gateway {route.gateway}")
            if route.interface:
                out.append(f'        set device "{_esc(route.interface)}"')
        if route.metric:
            # FortiOS admin distance (default 10); emit only when the
            # canonical metric is set so ordinary routes stay clean.
            out.append(f"        set distance {route.metric}")
        if route.description:
            # FortiOS uses ``set comment`` (singular) on static-route
            # entries; max 255 chars.
            # Ref: https://docs.fortinet.com/document/fortigate/7.4.0/cli-reference/522620/config-router-static
            out.append(f'        set comment "{_esc(route.description)}"')

    # A route of a VRF is left out under a review line: the output
    # puts no interface in a VRF, and FortiOS names a VRF by a number
    # (``set vrf <0-251>``, "Virtual Routing Forwarding ID", FortiOS
    # 7.4 CLI reference, "config router static"), which a VRF's name
    # does not give.  Written as an entry, it was a route of the
    # global table, routing traffic the source routed in another.
    for head, routes, v6 in (
        ("router static", v4_routes, False),
        ("router static6", v6_routes, True),
    ):
        if not routes:
            continue
        out.append(f"config {head}")
        idx = 0
        for route in routes:
            if route.vrf:
                out.append("    # review: " + review(
                    f"static route {route.destination} is in VRF "
                    f"{route.vrf}, and the output puts nothing in a VRF; "
                    f"not written"
                ))
                continue
            idx += 1
            out.append(f"    edit {idx}")
            _emit_route_body(route, v6=v6)
            out.append("    next")
        out.append("end")

    return "\n".join(out) + "\n"


def refuses_snmpv3_user(user, source_vendor: str) -> bool:
    """Whether an SNMPv3 user is written as a review line in place of
    the user, because a key of it cannot be used on FortiOS
    (:mod:`netcanon.migration._usm_keys`).

    The renderer asks it, and the codec's
    :meth:`~netcanon.migration.codecs.base.CodecBase.refuses_snmpv3_user`
    asks it of the same tree for the job's warning.
    """
    return bool(user.auth_protocol or user.priv_protocol) and not user_usm_is_migratable(
        user, source_vendor, "fortigate_cli",
    )
