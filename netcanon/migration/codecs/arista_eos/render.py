"""
Render path for Arista EOS CLI (``show running-config`` form).

Public function: :func:`render_intent` — :class:`CanonicalIntent`
in, EOS CLI text out.

Emits the same surfaces the parse path consumes: hostname, DNS, NTP,
SNMP (community / location / contact / trap-host / v3 user), local
users, RADIUS servers, VRF instances, VLANs, interfaces (with
IPv4/IPv6 incl. link-local scope + ``secondary`` trailer, VRF
binding, switchport mode, LAG membership, MTU, shutdown), LAG stub
stanzas, the DHCP server (``dhcp server [vrf <name>]`` and an
interface's ``dhcp server ipv4``: :mod:`.dhcp_pools`),
``interface Vxlan1`` (with ``vxlan source-interface`` + ``vxlan
udp-port`` + per-VNI mappings + L3-VNI mappings for VRF Type-5),
``router bgp <asn>`` blocks (for L3 VRF RD/RT and EVPN MAC-VRF per-
VLAN bindings), static routes, **classic VRRP groups** (a line a
statement, with a ``track`` object for each interface a group tracks:
:func:`_vrrp_group_lines`), and **VARP anycast-gateway** (per-SVI ``ip address virtual
X/Y [secondary]`` + ``ipv6 address virtual`` + system-wide
``ip virtual-router mac-address``).  Cross-vendor ``mode="carp"``
(OPNsense BSD CARP) or ``mode="hsrp"`` (NX-OS) groups surface as
``! review:`` comments — EOS only natively renders ``mode="vrrp"``.

Extracted verbatim from ``codec.py`` during the parse/render
split; behaviour is identical to the prior in-class
implementation.  The codec module's ``render()`` method is now a
one-line delegator to :func:`render_intent`.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any

from ..._bonds import ACTIVE_BACKUP, active_backup_review
from ..._logins import format_remote_login_comment
from ..._naming import sanitise_hostname
from ..._one_value import ADDRESSES, left_out, one_value_tree, splits
from ..._radius_secrets import (
    EOS_ENVELOPE,
    radius_secret_is_migratable,
    unwrap_native_secret,
)
from ..._radius_secrets import (
    format_review_comment as format_radius_review_comment,
)
from ..._roles import role_defined_line, same_platform
from ..._routing_instances import vlan_of_an_instance, with_each_vrf_declared
from ..._said import review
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
    unstated_cipher,
    user_usm_is_migratable,
    user_usm_kind,
)
from ..._vrrp_keys import why_not_written
from ...canonical.intent import CanonicalIntent
from ...limits import ticked
from .._helpers import (
    a_mode_not_written,
    charge_id_lines,
    client_beside_an_address,
    its_list_is_a_trunks,
    kept_access_line,
    kept_trunk_lines,
    mode_not_written_review,
    mtu_that_fits,
    native_vlan_stated,
    no_trap_community,
    no_vtep_source,
    one_mtu_written,
    second_host_line_doubted,
    smaller_mtu_review,
    switchport_trunk_allowed_value,
    switchport_trunk_native_value,
    tunnel_of_no_kind,
    two_vrfs_by_name,
    two_vrfs_lines,
    v3_group_lines,
    v3_group_not_declared,
    v3_groups_declared,
    v3_trap_host_words,
    v3_trap_user_not_written,
    vni_vlan_not_stated,
    vrf_on_its_first_record,
    vtep_source_address_of,
    wants_no_untagged_vlan,
    written_as_a_vrf_said,
)
from .._layer_two_ports import ports_in_no_vrf
from .._routed_ports import on_a_switched_port, ports_of_units
from .._vlan_service import SUSPEND, ServiceForms
from ..base import RenderError
from .dhcp_pools import render_pools
from .port_names import classify_port_name

# Arista-local emit-form vocabulary: maps the algorithm tokens
# emitted by :func:`classify_hash` to the matching ``secret <N>``
# type-tag tokens for the EOS CLI:
#
#   * ``plaintext`` (no separator) -> ``secret 0 <password>``
#   * ``5`` (Cisco bare-digit form, ``5 $1$..``) -> ``secret 5 $1$..``
#   * ``md5crypt`` (alias used by some sources) -> ``secret 5 $1$..``
#   * ``sha512`` (Arista vendor-tagged or generic ``$6$``)
#     -> ``secret sha512 $6$..``
#
# This table is the codec-LOCAL emit-form dispatch (similar to
# Aruba's ``_AOS_KNOWN_ALGORITHMS``); the cross-vendor migratability
# decision (which algorithms EOS literally cannot consume) lives in
# the shared :mod:`netcanon.migration._user_secrets` module under
# ``_TARGET_ACCEPTS["arista_eos"]``, and is consulted via
# :func:`is_migratable`.  The keys here mirror that accepted set
# exactly — keep them in sync.
#
# Anything outside this set (bcrypt ``$2y$``, Cisco type-7/8/9,
# FortiGate ENC blobs) cannot be re-emitted on Arista — the codec
# has to fall back to a review-comment line so the source hash
# never reaches the wire.  Issue #1 in user_smoke_findings.md
# (CRITICAL security disclosure: bcrypt was leaking through the
# previous opaque ``secret 5 bcrypt:$2y$..`` fallback).
_ARISTA_SECRET_TYPE: dict[str, str] = {
    "plaintext": "0",
    "5":         "5",
    "md5crypt":  "5",
    "sha512":    "sha512",
}


# Native Arista physical-port name shapes.  Used by the empty-stub
# elision predicate to decide whether a content-free canonical
# iface is "really there" (target-vendor-shaped operator stub
# with no body) vs a foreign-vendor leak (e.g. OPNsense ``igc0``
# arriving via a cross-vendor render).  Mirrors the Junos
# ``_IS_JUNOS_PHYSICAL_PORT_RE`` policy from commit ``0fdf7e9``.
_IS_ARISTA_PHYSICAL_PORT_RE = re.compile(
    r"^(?:"
    r"Ethernet\d+(?:/\d+)?"           # Ethernet1, Ethernet50/3 breakout
    r"|Loopback\d+"                   # Loopback0
    r"|Vlan\d+"                       # Vlan10 (SVI)
    r"|Management\d+"                 # Management1
    r"|Port-Channel\d+"               # Port-Channel5
    r"|Vxlan\d+"                      # Vxlan1 (always emitted with body)
    r")$"
)


def _radius_key_text(key: str) -> str:
    """What follows ``key`` for a secret the RADIUS policy let through.

    A value behind ``EOS_ENVELOPE`` goes back as the device wrote it
    (``7 <blob>``).  A secret as typed is written as it is: one that is
    not one word -- a secret that begins with a type token and a space
    among them -- is left out before this is asked, since EOS reads the
    key a word at a time.
    """
    if key.startswith(EOS_ENVELOPE):
        return key[len(EOS_ENVELOPE):]
    return unwrap_native_secret(key)


def lag_channel(lag_name: str) -> str | None:
    """The channel a member of the LAG *lag_name* is written into
    (``channel-group <N>``), or None where the name is no
    ``Port-Channel<N>`` of EOS's and the member is written with no
    channel line.  The renderer and the job's warning for an
    active-backup LAG (``AristaEOSCodec.aggregate_written_for``)
    both read it."""
    target = _normalise_lag_name_to_arista(lag_name) or lag_name
    m = re.match(r"^Port-Channel(\d+)$", target)
    return m.group(1) if m is not None else None


def _trap_host_lines(snmp: Any, users_written: set[str]) -> list[str]:
    """The ``snmp-server host`` lines of *snmp*'s trap hosts.

    Args:
        snmp: The tree's SNMP block.
        users_written: The v3 users the output writes, by name: a host
            sent SNMPv3 notifications as another is a comment line
            (:func:`v3_trap_user_not_written`).
    """
    lines: list[str] = []
    written: dict[str, set[str]] = {}
    for host in snmp.trap_hosts:
        # A host sent informs is `informs` after its address, in its
        # line and in any review line that stands for it.
        where = f"snmp-server host {host.address}" + (
            " informs" if host.notification == "inform" else ""
        )
        if host.v3_user:
            if host.v3_user not in users_written:
                lines.append(v3_trap_user_not_written("!", where, host.v3_user))
                continue
            sent = v3_trap_host_words(host)
        else:
            community = snmp.community_of(host)
            if splits(community):
                lines.append("! " + left_out(where, "Arista EOS"))
                continue
            if not community:
                lines.append(no_trap_community("!", where))
                continue
            sent = f"version 2c {community}"
        # A line of another kind for the address is another line too.
        line = f"{where} {sent}"
        before = written.setdefault(host.address, set())
        if before and line not in before:
            lines.append(second_host_line_doubted("!", where, "Arista EOS"))
        before.add(line)
        lines.append(line)
    return lines


def _normalise_lag_name_to_arista(name: str) -> str | None:
    """Translate a canonical LAG name to Arista's ``Port-Channel<N>`` form.

    Arista's EOS User Manual ("Channel groups" chapter) requires the
    ``Port-Channel<N>`` syntax (capital ``C``).  Foreign-vendor LAG
    names that arrive on the canonical tree get mapped here:

      * ``Port-Channel<N>``  — already native, returned as-is.
      * ``Port-channel<N>``  — Cisco IOS form; capitalise the ``C``.
      * ``ae<N>``            — Junos form; trailing digits → index.
      * ``Trk<N>`` / ``trk<N>`` — Aruba AOS-S form.
      * ``bond<N>``          — MikroTik / Linux bonding form.
      * ``lagg<N>``          — OPNsense / FreeBSD form.

    Returns ``None`` when the name has no trailing digit (we'd be
    guessing the channel-group index, which would silently misbind
    the LAG to channel 1 in EOS).  Caller MUST handle ``None`` —
    typically by falling back to passing the name verbatim through
    the empty-stub elision policy.
    """
    if re.match(r"^Port-Channel\d+$", name):
        return name
    m = re.match(r"^Port-channel(\d+)$", name)
    if m:
        return f"Port-Channel{m.group(1)}"
    m = re.match(
        r"^(?:ae|[Tt]rk|bond|lagg)(\d+)$", name,
    )
    if m:
        return f"Port-Channel{m.group(1)}"
    return None


#: The line that carries a trunk's allowed list, up to its first id
#: (or the word ``none``).
_ALLOWED_VLAN_LEAD = "   switchport trunk allowed vlan "


def _routed(iface: Any) -> bool:
    """Whether the interface is written as a routed port (``no
    switchport``).

    L3 flip needed when we emit an IP address on a port that doesn't
    already indicate L3 (Ethernet<N> physical).  A routed
    sub-interface (name contains ``.``) is inherently L3 on EOS and
    takes NO ``no switchport`` -- it carries ``encapsulation dot1q``
    instead (Batfish rejects ``no switchport`` on a sub-interface).
    Such a port is written no switchport lines of a mode it is not
    in, and its list is not counted (:func:`charge_id_lines`).  A
    port that takes its address by DHCP is routed as well.
    """
    return bool(
        (iface.ipv4_addresses or iface.dhcp_client)
        and iface.name.lower().startswith("ethernet")
        and "." not in iface.name
    )


#: A port or a port channel by its name, whole: what is switched on EOS
#: until it says ``no switchport``.  Not ``Management1``, a loopback, a
#: VLAN interface, a tunnel, ``Vxlan1`` or a sub-interface.
_SWITCHED_BY_DEFAULT_RE = re.compile(
    r"(?:Ethernet|Port-Channel)\d++(?:/\d++)*+", re.IGNORECASE,
)


def _is_a_port(name: str) -> bool:
    """Whether *name* is an EOS port that is switched by default."""
    return _SWITCHED_BY_DEFAULT_RE.fullmatch(name) is not None


def _says_no_switchport(iface: Any, parents: frozenset[str]) -> bool:
    """Whether the interface is given the line ``no switchport``.

    "By default, Ethernet and Port Channel interfaces are in switched
    port mode", and a switched port ignores its IP configuration
    (Arista, EOS User Manual, read as a search excerpt).  So the line
    belongs on every one of them that has an address of either family,
    on one that carries sub-interfaces, and on one the source says is
    routed (*parents*, in lower case: ``PortsOfUnits.routed``).  A name
    that has a stanza of each kind has it where its VRF is put
    (:func:`.._helpers.vrf_on_its_first_record`).
    Up to 0.8.2 it was written for :func:`_routed` alone: a port
    channel's address and a port's only IPv6 address did nothing.

    A port in a switchport mode is written as before, whatever else it
    has, and a member of a port channel carries no sub-interface.
    """
    if _routed(iface):
        return True
    if iface.switchport_mode is not None or not _is_a_port(iface.name):
        return False
    return bool(
        iface.ipv4_addresses or iface.ipv6_addresses
        or iface.dhcp_client or iface.dhcp_client_v6
        or (iface.name.lower() in parents and not iface.lag_member_of)
        or (iface.vrf and iface._no_switchport)
    )


def _tunnel_end_lines(iface: Any) -> list[str]:
    """The lines of a tunnel's two ends.

    The forms are the ones Arista's AVD writes after ``tunnel mode``:
    ``tunnel source interface <name>`` or ``tunnel source <address>``,
    then ``tunnel destination <address>``.  A destination that is a
    host name (IOS-XE takes one) is not written: no Arista source this
    codec has shows that EOS takes one, so a review line says the
    tunnel is written without it.  Up to 0.8.2 no end was written, and
    the matrix listed the three paths unsupported.
    """
    lines = []
    if iface.tunnel_source_interface:
        lines.append(f"   tunnel source interface {iface.tunnel_source_interface}")
    elif iface.tunnel_source_address:
        lines.append(f"   tunnel source {iface.tunnel_source_address}")
    destination = iface.tunnel_destination
    if destination:
        try:
            ipaddress.ip_address(destination)
        except ValueError:
            lines.append("   ! review: " + review(
                f"the tunnel's destination is a host name ({destination}), "
                "and this codec writes an address only: the tunnel is "
                "written without it",
                f"interface {iface.name}",
            ))
        else:
            lines.append(f"   tunnel destination {destination}")
    return lines


#: What a VRF's route targets may be where the config has no VXLAN.
_ROUTE_TARGETS_OF_NO_VNI = (
    "the source has no VXLAN, so the route targets below may be those of "
    "an MPLS VPN; EOS keeps them by address family, and takes "
    "`route-target import vpn-ipv4 <rt>` for one of IPv4"
)


def _route_target_lines(ri: Any, states_vxlan: bool) -> list[str]:
    """The route targets of a ``vlan <id>`` or ``vrf <name>`` block of
    ``router bgp``.

    The two blocks take two statements (Arista, EOS User Manual, "EVPN
    and VCS Commands").  A VLAN's is ``route-target {import | export |
    both} <rt>``.  A VRF's is ``route-target {import | export} {evpn |
    vpn-ipv4 | vpn-ipv6} <rt>``: it has no ``both``, and names the
    address family.  The tree does not keep the family.  ``evpn`` is
    written, and where no VNI in the config says that the VRF is one of
    a VXLAN fabric, a comment line for the operator says so.

    Args:
        ri: The routing instance.
        states_vxlan: Whether the config maps a VLAN or a VRF to a VNI.
    """
    if ri.instance_type == "mac-vrf":
        if ri.rt_imports == ri.rt_exports:
            return [f"      route-target both {rt}" for rt in ri.rt_imports]
        return [
            *(f"      route-target import {rt}" for rt in ri.rt_imports),
            *(f"      route-target export {rt}" for rt in ri.rt_exports),
        ]
    lines = [
        *(f"      route-target import evpn {rt}" for rt in ri.rt_imports),
        *(f"      route-target export evpn {rt}" for rt in ri.rt_exports),
    ]
    if lines and not states_vxlan:
        place = f"vrf {ri.name}"
        lines.insert(0, "      ! review: " + review(
            f"{place}: {_ROUTE_TARGETS_OF_NO_VNI}", place,
        ))
    return lines


#: The ids Arista gives a virtual router ("vrrp ipv4": "Settings range
#: from 1 to 255").
_VRRP_GROUP_MAX = 255

#: The priorities a group takes ("vrrp priority-level": 1 to 254).
_PRIORITY_MAX = 254

#: The most a tracked object lowers a priority by ("vrrp tracked-object",
#: and AVD's "Decrement VRRP priority by 1-254.").
_DECREMENT_MAX = 254

#: The longest advertisement interval, in seconds ("vrrp advertisement
#: interval": 1 to 255).
_INTERVAL_MAX = 255

#: The longest description of a group ("vrrp session description": at
#: most 80 characters).
_DESCRIPTION_MAX = 80


def _track_objects(tree: CanonicalIntent) -> dict[str, str]:
    """The track object each interface a VRRP group tracks by a
    decrement is given: ``TRACK1``, ``TRACK2``, in the order the groups
    name them.

    EOS tracks an object, never an interface (``vrrp <id> tracked-object
    <object> decrement <n>``), and the object an interface's line
    protocol (``track <object> interface <name> line-protocol``).  A
    name that is not one word, which such a line cannot take, is given
    none, nor one a group tracks by no decrement
    (:func:`_tracking_lines` says why).

    Returns:
        Interface name to object name.
    """
    names: dict[str, str] = {}
    for iface in ticked(tree.interfaces):
        for group in iface.vrrp_groups:
            if group.mode != "vrrp" or not 1 <= group.group_id <= _VRRP_GROUP_MAX:
                continue
            for tracked in group.track_interfaces:
                if (
                    tracked in group.track_decrements
                    and tracked not in names
                    and len(tracked.split()) == 1
                ):
                    names[tracked] = f"TRACK{len(names) + 1}"
    return names


def _tracking_lines(
    group: Any, where: str, track_objects: dict[str, str],
) -> list[str]:
    """What *group* tracks, a line for each interface.

    ``vrrp <id> tracked-object`` needs an action, ``decrement <n>`` or
    ``shutdown``: an interface the source tracks by no decrement it
    states is a ``! review:`` line, and no amount is made up for it.
    Up to 0.8.2 the lines were ``vrrp <id> track <interface>``, a form
    Arista's manual does not have.
    """
    gid = group.group_id
    lines = []
    for tracked in group.track_interfaces:
        cost = group.track_decrements.get(tracked)
        name = track_objects.get(tracked)
        if cost is None:
            lines.append("   ! review: " + review(
                f"vrrp {gid} tracks {tracked}, and the source states no "
                "decrement: EOS tracks by a decrement or a shutdown, so "
                "the tracking is not written",
                where,
            ))
            continue
        if name is None:
            lines.append("   ! review: " + review(
                f"vrrp {gid} tracks {tracked}, a name of more than one "
                "word, which no track line takes: the tracking is not "
                "written",
                where,
            ))
            continue
        if cost > _DECREMENT_MAX:
            lines.append("   ! review: " + review(
                f"vrrp {gid} tracks {tracked} by a decrement of {cost}: "
                f"{_DECREMENT_MAX}, the most EOS takes, is written",
                where,
            ))
            cost = _DECREMENT_MAX
        lines.append(f"   vrrp {gid} tracked-object {name} decrement {cost}")
    return lines


def _vrrp_key_line(group: Any, where: str) -> list[str]:
    """The line of *group*'s key, or a comment that says why there is
    none and never what the key is."""
    gid = group.group_id
    scheme, _, key = group.authentication.partition(":")
    if not group.authentication:
        return []
    if scheme not in ("md5", "plain"):
        return [
            f"   ! vrrp {gid} authentication -- review: " + review(
                why_not_written(group.authentication, "EOS"),
                f"{where}, vrrp {gid} authentication",
            )
        ]
    if not key:
        return ["   ! review: " + review(
            f"vrrp {gid} states an authentication type and no key: none is "
            "written",
            where,
        )]
    if splits(key):
        # The key is one word; the group is kept without it.
        return ["   ! " + left_out(f"vrrp {gid} authentication", "Arista EOS")]
    if scheme == "md5":
        return [f"   vrrp {gid} peer authentication ietf-md5 key-string 0 {key}"]
    return [f"   vrrp {gid} peer authentication text {key}"]


def _vrrp_group_lines(
    group: Any, name: str, track_objects: dict[str, str],
) -> list[str]:
    """The lines of an IETF VRRP *group* of the interface *name*, in the
    form of Arista's manual ("VRRP and VARP").

    A group has ONE primary address, and a later ``vrrp <id> ipv4`` line
    replaces it ("subsequent vrrp ipv4 commands reassign the virtual
    router's primary IP address"), so each address after the first is a
    ``secondary``.  Up to 0.8.2 each was a line of its own with no
    ``secondary``, and the switch kept the last alone.

    A group of version 3 that has an IPv4 address is written ``vrrp
    <id> ipv4 version 3``; version 2 is EOS's default for IPv4, and a
    group's IPv6 addresses run version 3 alone, so neither has a line
    (:func:`_vrrp_version_line`).  Nor is a key written for a group EOS
    runs in version 3 (:func:`_runs_version_3`): a comment line says so.
    """
    gid = group.group_id
    where = f"interface {name}"
    if not 1 <= gid <= _VRRP_GROUP_MAX:
        return ["   ! review: " + review(
            f"vrrp group {gid} is not written: an EOS group is 1 through 255",
            where,
        )]
    lines = [
        f"   vrrp {gid} ipv4 {vip}" + (" secondary" if at else "")
        for at, vip in enumerate(group.virtual_ips)
    ]
    lines += _vrrp_version_line(group)
    lines += [f"   vrrp {gid} ipv6 {vip6}" for vip6 in group.virtual_ipv6s]
    priority = group.priority
    if not 1 <= priority <= _PRIORITY_MAX:
        # 255 is the priority of a router that owns the address.
        priority = _PRIORITY_MAX if priority else 1
        lines.append("   ! review: " + review(
            f"vrrp {gid} has priority {group.priority}: {priority}, the "
            "nearest EOS takes, is written",
            where,
        ))
    if priority != 100:
        lines.append(f"   vrrp {gid} priority-level {priority}")
    # Arista's default is ``preempt`` enabled; emit explicit
    # ``no vrrp <gid> preempt`` only when disabled.
    if not group.preempt:
        lines.append(f"   no vrrp {gid} preempt")
    if len(group.description) > _DESCRIPTION_MAX:
        lines.append("   ! review: " + review(
            f"the description of vrrp {gid} is longer than the "
            f"{_DESCRIPTION_MAX} characters EOS takes: it is not written",
            where,
        ))
    elif group.description:
        lines.append(f"   vrrp {gid} session description {group.description}")
    lines += _tracking_lines(group, where, track_objects)
    if group.advertisement_interval > _INTERVAL_MAX:
        lines.append("   ! review: " + review(
            f"vrrp {gid} advertises every {group.advertisement_interval} "
            f"seconds, past the {_INTERVAL_MAX} EOS takes: the interval is "
            "not written",
            where,
        ))
    elif group.advertisement_interval not in (0, 1):
        lines.append(
            f"   vrrp {gid} advertisement interval "
            f"{group.advertisement_interval}"
        )
    if group.virtual_mac:
        lines.append("   ! review: " + review(
            f"the source gives vrrp {gid} a MAC of its own, which no EOS "
            "statement sets: the group answers with the MAC VRRP gives it",
            where,
        ))
    if group.authentication and _runs_version_3(group):
        return [*lines, "   ! review: " + review(
            f"vrrp {gid} is written without its key: EOS runs the group in "
            "VRRP version 3, which has no authentication (RFC 5798)",
            where,
        )]
    return lines + _vrrp_key_line(group, where)


def _vrrp_version_line(group: Any) -> list[str]:
    """``vrrp <id> ipv4 version 3`` for a group of version 3 that has an
    IPv4 address, and no line for any other (:func:`_vrrp_group_lines`)."""
    if group.virtual_ips and group.vrrp_version == 3:
        return [f"   vrrp {group.group_id} ipv4 version 3"]
    return []


def _runs_version_3(group: Any) -> bool:
    """Whether EOS runs *group* in VRRP version 3: a group the tree holds
    as version 3, and a group of IPv6 addresses alone, which EOS runs in
    version 3 whatever is stated (EOS User Manual 4.37.1F, "VRRP and
    VARP").  EOS takes a key for version 2 alone: its manual gives ``peer
    authentication`` to VRRPv2, IPv4 only."""
    return group.vrrp_version == 3 or bool(group.virtual_ipv6s and not group.virtual_ips)


#: ``state suspend`` under a VLAN (Arista, *EOS User Manual*, "Virtual
#: LANs"); whether VLAN 1 takes it is not said there.
_SERVICE = ServiceForms("arista_eos", "EOS", {SUSPEND: ((2, 4094),)})


def render_intent(tree: Any) -> str:  # noqa: C901
    """Render a :class:`CanonicalIntent` as Arista EOS CLI text.

    Raises:
        RenderError: If *tree* is not a :class:`CanonicalIntent`.
    """
    if not isinstance(tree, CanonicalIntent):
        raise RenderError(
            "arista_eos: tree must be a CanonicalIntent.",
            yang_path="/",
        )

    # Materialise port-centric switchport state from VLAN-centric
    # membership lists.  Required for cross-vendor renders from
    # codecs that emit no per-port stanzas (Aruba AOS-S, OPNsense)
    # — without this, a tree whose only L2 information lives in
    # ``CanonicalVlan.tagged_ports`` / ``untagged_ports`` would
    # render bare ``interface 1/1`` stubs with no
    # ``switchport access vlan N`` lines, dropping every VLAN
    # membership end-to-end.  Idempotent + additive — same-vendor
    # round-trips where iface fields are already populated are
    # no-ops.  Mirrors the same call in the Cisco IOS-XE CLI and
    # Junos render paths.
    from ...canonical.transforms import (
        project_vlan_to_switchport,
        synthesize_svis_from_vlan_l3,
    )
    project_vlan_to_switchport(tree)

    # A name that is not one word where EOS reads one is written as
    # one, at every place it goes; an address is left out; a location,
    # whose place Arista shows with one word only, is written and said.
    # Policy: :mod:`netcanon.migration._one_value`.
    tree, one_value_said = one_value_tree(
        tree, "EOS",
        names=("hostname", "vlans[].name", "routing_instances[].name"),
        addresses=ADDRESSES,
        unread_text=("snmp.location",),
    )
    # A port of an instance that is no VRF is in none.
    tree, one_value_said = ports_in_no_vrf(tree, one_value_said)
    # A VRF the source uses and does not declare is declared.
    if not same_platform(tree.source_vendor, "arista_eos"):
        tree = with_each_vrf_declared(tree)

    # Inverse SVI fold: materialise ``interface Vlan<N>`` stanzas for
    # VLANs that carry L3 (``ipv4_addresses``) but have no sibling
    # ``Vlan<N>`` interface — the shape a Junos ``irb`` + ``l3-interface``
    # source produces.  Non-mutating: rendered alongside tree.interfaces
    # below, NOT appended to the (potentially reused) intent.  Empty for
    # same-vendor renders (the Vlan<N> interface is already present).
    synth_svis = synthesize_svis_from_vlan_l3(tree)

    # A trunk's allowed list is written out below as ranges (every
    # VLAN is no line, and no VLAN the word), and so is the list a port
    # that is not a trunk keeps, unless it is written as a routed port:
    # the lines are counted here, before the first character.
    charge_id_lines(
        [*tree.interfaces, *synth_svis], _ALLOWED_VLAN_LEAD,
        codec="arista_eos", kept=lambda iface: not _routed(iface),
    )

    out: list[str] = []
    out.append("! Generated by netcanon-translator (arista_eos target)")
    out += [f"! {said}" for said in one_value_said]
    out.append("!")
    if tree.hostname:
        # Arista's hostname parser rejects whitespace — ``hostname
        # Quinta Router`` round-trips through the EOS parser as ``""``
        # (regex ``\s*$`` refuses the trailing token).  Sanitise to
        # ``Quinta_Router`` so the emitted wire form is consumable.
        # Single-token names emit unchanged; cross-vendor concern
        # flagged from the mikrotik_routeros Phase 4b agent.
        out.append(f"hostname {sanitise_hostname(tree.hostname)}")
        out.append("!")
    if tree.timezone:
        # A name of the tz database, as EOS takes it (``clock timezone
        # US/Pacific``); UTC is ``UTC``.
        out.append(f"clock timezone {tree.timezone}")
        out.append("!")

    if tree.dns_servers:
        for dns in tree.dns_servers:
            out.append(f"ip name-server vrf default {dns}")
        out.append("!")
    if tree.domain:
        out.append(f"dns domain {tree.domain}")
        out.append("!")
    if tree.ntp_servers:
        for ntp in tree.ntp_servers:
            out.append(f"ntp server {ntp}")
        out.append("!")
    if tree.syslog_servers:
        for syslog in tree.syslog_servers:
            out.append(f"logging host {syslog}")
        out.append("!")

    if tree.snmp is not None:
        # A community is one word: a second word would be read as the
        # next argument (a view, or an ACL name), not refused.  One that
        # holds white space is left out, with every trap host that would
        # carry it.  Policy: :mod:`netcanon.migration._one_value`.  Each
        # community is written with its access, ``ro`` or ``rw``.
        for c in tree.snmp.communities:
            if splits(c.community):
                out.append(
                    "! " + left_out("an SNMP community", "Arista EOS"),
                )
            else:
                access = "rw" if c.read_write else "ro"
                out.append(f"snmp-server community {c.community} {access}")
        if tree.snmp.location:
            out.append(f"snmp-server location {tree.snmp.location}")
        if tree.snmp.contact:
            out.append(f"snmp-server contact {tree.snmp.contact}")
        # A trap host REQUIRES a community (or v3 user) on EOS: a bare
        # `snmp-server host <ip>` is rejected, and it also threw away
        # the community the source populated.  Where the tree holds no
        # community the host is a comment line: a community is a
        # credential, and none is invented (`no_trap_community`).
        # Each host is sent its own community.  A second host of one
        # address, sent another community, is written under a doubt line:
        # no Arista page found says whether that line adds a receiver or
        # replaces the first (`second_host_line_doubted`).  A host sent
        # SNMPv3 notifications names its user (`version 3 {noauth | auth
        # | priv} <user>`), and is written only beside that user: the
        # hosts go here, and are made after the users (`_trap_host_lines`).
        hosts_at = len(out)
        users_written: set[str] = set()
        # Each user written, for the groups declared before them, and
        # what is declared, for each user to be checked against.
        written: list = []
        declared = v3_groups_declared(tree.snmp.v3_users, default="v3group")
        # SNMPv3 users.  ``aes128`` canonical → ``aes`` on EOS wire
        # (Arista accepts both but the bare form is the
        # platform-natural default); ``aes192`` / ``aes256`` emit
        # one-token form.  Users with no auth / no priv emit the
        # bare ``v3`` line — noAuthNoPriv is a valid USM mode.
        for u in tree.snmp.v3_users:
            # ⚠️ This slot takes the operator's PASSPHRASE -- EOS derives the
            # localised key from it at commit and thereafter displays the
            # derived form (``auth sha <key> localized <engineID>``, which
            # this codec's parser deliberately does not match).  A value that
            # is ALREADY a key (NX-OS ``localizedkey``, Junos
            # ``authentication-key``, VyOS ``encrypted-password``, AOS-CX
            # ciphertext, FortiGate ``ENC``) fed back through that derivation
            # yields a user that commits cleanly and authenticates nobody.
            # Refuse it; a passphrase source was already correct and is
            # untouched.  Policy: :mod:`netcanon.migration._usm_keys`.
            if refuses_snmpv3_user(u, tree.source_vendor):
                kind = user_usm_kind(u, tree.source_vendor)
                out.append(
                    f"! snmpv3 user {u.name} -- review: a {kind} USM key "
                    f"belongs to the source agent, so EOS cannot re-derive "
                    f"it; re-create this user and re-key it on the target"
                )
                continue
            # Name, group and both passphrases are one word each here.
            if any(
                splits(v) for v in (
                    u.name, u.group, u.auth_passphrase, u.priv_passphrase,
                )
            ):
                out.append(
                    "! " + left_out(f"snmpv3 user {u.name}", "Arista EOS")
                )
                continue
            # A privacy key that names no cipher is said in place of
            # the user: written with another cipher, or with none, it
            # is not the user the source holds.
            said = unstated_cipher(u, tree.source_vendor, "arista_eos")
            if said:
                out.append("! " + said)
                continue
            # AES-192 / AES-256 with a hash too short for the key: EOS
            # extends the key with the AES draft's method, and a source
            # that extends it with Cisco's is another user here.
            fit = aes_key_fit(u, tree.source_vendor, "arista_eos", "Arista EOS")
            if fit.refused:
                out.append("! " + fit.refused)
                continue
            if fit.doubted:
                out.append("! " + fit.doubted)
            # The group is declared before the users where the tree
            # states what it grants; where it does not, the user is in a
            # group this output does not declare, and a line says so.
            group = u.group or "v3group"
            undeclared = v3_group_not_declared(
                u, group, "Arista EOS", declared=declared,
            )
            if undeclared:
                out.append("! " + undeclared)
            parts = [f"snmp-server user {u.name} {group} v3"]
            # Recovering an already-localised key is only half the job: the
            # bare slot takes a PASSPHRASE and EOS derives from it, so the key
            # must go back out behind its own ENGINE clause or the switch
            # derives a key from a key (same-vendor re-render).
            if u.engine_id and classify_usm_key(
                u.auth_passphrase, tree.source_vendor, u.auth_kind,
            ) != PLAINTEXT:
                parts.append(f"localized {u.engine_id}")
            if u.auth_protocol:
                parts.append(
                    f"auth {u.auth_protocol} {u.auth_passphrase}"
                )
            if u.priv_protocol:
                wire_priv = (
                    "aes" if fit.protocol == "aes128"
                    else fit.protocol
                )
                parts.append(f"priv {wire_priv} {u.priv_passphrase}")
            out.append(" ".join(parts))
            users_written.add(u.name)
            written.append(u)
        out[hosts_at:hosts_at] = [
            *v3_group_lines(
                written, "v3", beside=tree.snmp.v3_users, default="v3group",
            ),
            *_trap_host_lines(tree.snmp, users_written),
        ]
        if (
            tree.snmp.communities or tree.snmp.location
            or tree.snmp.contact or tree.snmp.trap_hosts
            or tree.snmp.v3_users
        ):
            out.append("!")

    # --- Local users ---
    #
    # Hash-emit policy (Wave 2, fixes finding #1 in
    # user_smoke_findings.md — CRITICAL security disclosure).
    # Before the fix, foreign hashes from any source vendor were
    # emitted verbatim under an opaque ``secret 5 <blob>`` line,
    # which:
    #
    #   1. Leaked the literal hash payload onto the wire (a
    #      security finding when the source captured a bcrypt
    #      ``$2y$..`` from an OPNsense / pfSense / FreeBSD box).
    #   2. Used the wrong type tag — ``secret 5`` means md5crypt
    #      to EOS; bcrypt is not natively consumable.  EOS would
    #      either reject at commit time or, worse, treat the
    #      literal as opaque junk.
    #
    # Now we consult the shared :func:`is_migratable` policy as the
    # canonical source-of-truth for "can EOS consume this hash";
    # when migratable, :func:`classify_hash` resolves the algorithm
    # token and :data:`_ARISTA_SECRET_TYPE` (the codec-local emit-
    # form vocabulary) supplies the matching ``secret <N>`` tag.
    # The shared accepted-set covers exactly the same algorithms as
    # ``_ARISTA_SECRET_TYPE`` — keeping the dispatch table local
    # documents the EOS CLI grammar that consumes the tag verbatim
    # (similar to Aruba's ``_AOS_KNOWN_ALGORITHMS``).  Unmigratable
    # hashes fall through to a comment-form ``! user "X" --
    # review:`` line so the operator gets an
    # explicit "reset this password" signal and the rendered config
    # commits clean.
    #
    # Round-trip path: native parse stores hashes as
    # ``arista:<alg>:<payload>`` (the vendor-tagged form), which
    # ``classify_hash`` resolves to ``(<alg>, <payload>)`` — so
    # the existing native round-trip stays byte-identical.
    if tree.local_users:
        defined = frozenset(tree.roles_defined)
        for user in tree.local_users:
            # Hash-gate: when the shared policy reports the source
            # hash isn't migratable to ``arista_eos`` (i.e. EOS's
            # ``secret`` command can't consume the payload), drop
            # the entire ``username`` declaration and emit ONLY the
            # review comment.  Mirrors the cisco_iosxe_cli pattern
            # (render.py ~line 113): leaving an orphan ``username
            # X role Y`` line with no ``secret`` clause creates a
            # passwordless account on commit, defeating the gate.
            # Finding #16 in user_smoke_findings.md (post-fix
            # re-paste).
            # An account the source gives no password is a review line
            # too.  It was written ``nopassword``: an account that logs
            # in with none, from the console and wherever remote login
            # without a password is allowed.
            if user.remote_login is not None:
                out.append(format_remote_login_comment(
                    user, "exclamation", "Arista EOS",
                ))
                continue
            if holds_no_secret(user.hashed_password):
                out.append(format_empty_hash_comment(
                    user.name, comment_syntax="exclamation",
                    target_label="Arista EOS",
                ))
                continue
            algorithm, payload = classify_hash(user.hashed_password)
            if not is_migratable(user.hashed_password, "arista_eos"):
                out.append(format_review_comment(
                    user.name, algorithm,
                    comment_syntax="exclamation",
                    target_label="Arista EOS",
                ))
                continue
            secret_tag = _ARISTA_SECRET_TYPE[algorithm]
            # The role is written as it stands (or not at all) only
            # from a tree an EOS parser read.  From another platform
            # it is a name EOS does not have, and EOS gives an account
            # whose role it does not have its default role
            # (network-operator unless configured otherwise), so the
            # role is chosen from the privilege level instead, as the
            # switch prints its own administrator.
            # :mod:`netcanon.migration._roles`.
            if same_platform(tree.source_vendor, "arista_eos"):
                role = user.role
            elif user.privilege_level >= 15:
                role = "network-admin"
            else:
                role = "network-operator"
            # Name, role and secret are one word each on this line (a
            # user name and a password take no white space); the account
            # is left out whole rather than altered.
            if splits(user.name) or splits(role) or splits(payload):
                out.append(
                    "! " + left_out(f"username {user.name}", "Arista EOS")
                )
                continue
            # An account in a role the source config defines has a
            # comment line for the operator above it: the output does
            # not define the role (:func:`role_defined_line`).
            note = role_defined_line(
                user, tree.source_vendor, defined, "arista_eos", "exclamation",
            )
            if note:
                out.append(note)
            parts = [f"username {user.name}"]
            if user.privilege_level and user.privilege_level != 1:
                parts.append(f"privilege {user.privilege_level}")
            if role:
                parts.append(f"role {role}")
            parts.append(f"secret {secret_tag} {payload}")
            out.append(" ".join(parts))
        out.append("!")

    # --- RADIUS servers (Tier 2) ---
    # Arista accepts the Cisco-derived ``radius-server host <ip>
    # auth-port <N> acct-port <N> key <secret>`` one-liner form
    # (legacy IOS grammar that EOS preserved).  We emit that shape
    # because it's the documented round-trip form for cross-vendor
    # ingest from Aruba AOS-S (``radius-server host <ip>`` +
    # separate ``radius-server key "<secret>"``) — see
    # ``aruba_aoss__arista_eos.yaml`` radius_servers expectation.
    # RADIUS shared secrets are NOT engineID-salted, so cross-
    # vendor migration of the key works without re-keying.
    if tree.radius_servers:
        for server in tree.radius_servers:
            parts = [f"radius-server host {server.host}"]
            if server.auth_port and server.auth_port != 1812:
                parts.append(f"auth-port {server.auth_port}")
            if server.acct_port and server.acct_port != 1813:
                parts.append(f"acct-port {server.acct_port}")
            # (#482) Gate the shared secret on PROVENANCE.  A FortiGate
            # `fortios:ENC <blob>` is encrypted under that device's own
            # key: writing it into EOS's literal-secret slot produces a
            # config that commits and authenticates nobody, and hands
            # the blob to anything that later strips the envelope.
            refused = False
            split = False
            if server.key:
                if not radius_secret_is_migratable(
                    server.key, tree.source_vendor, "arista_eos",
                ):
                    refused = True
                elif not server.key.startswith(EOS_ENVELOPE) and splits(
                    _radius_key_text(server.key),
                ):
                    # A key that is not one word is the one-value rule's:
                    # left out, the server kept.  No Arista page here
                    # says the key runs to the end of the line.
                    split = True
                else:
                    parts.append(f"key {_radius_key_text(server.key)}")
            out.append(" ".join(parts))
            if split:
                out.append("! " + left_out(
                    f"the key of RADIUS server {server.host}", "Arista EOS",
                ))
            if refused:
                out.append(
                    format_radius_review_comment(
                        server.host,
                        comment_syntax="exclamation",
                        target_label="Arista EOS",
                        secret=server.key,
                    )
                )
        out.append("!")

    # --- DHCP server (Tier 2): a ``dhcp server [vrf <name>]`` for each
    #     VRF of the pools, a ``subnet`` for each pool, and the
    #     interfaces that take ``dhcp server ipv4`` below
    #     (:mod:`.dhcp_pools`, which cites Arista's manual and AVD).
    dhcp = render_pools(tree.dhcp_servers, [*tree.interfaces, *synth_svis])
    out.extend(dhcp.lines)

    # --- VRF instances (GAP 6) — declare every canonical L3 VRF
    #     via ``vrf instance <name>``.  RD + RTs emit later
    #     under router-bgp / vrf <name>.  GAP-EVPN-1 mac-vrf
    #     entries are NOT L3 VRFs and skip this block — they're
    #     emitted purely under router-bgp / vlan <vid>.
    #     One that a port with an address is in is declared all the
    #     same: EOS puts no port in a VRF it does not have.
    in_a_vrf = {iface.vrf for iface in tree.interfaces if iface.vrf}
    l3_vrfs = [
        ri for ri in tree.routing_instances
        if ri.instance_type != "mac-vrf" or ri.name in in_a_vrf
    ]
    if l3_vrfs:
        for ri in l3_vrfs:
            # A Junos virtual switch is no L3 VRF either, and is said.
            # Under router-bgp a MAC-VRF gets no rd and no route-target.
            said = written_as_a_vrf_said(
                ri, f"vrf instance {ri.name}",
                with_targets=ri.instance_type != "mac-vrf",
            )
            if said:
                out.append(f"! review: {said}")
            out.append(f"vrf instance {ri.name}")
        out.append("!")

    # --- VLANs ---
    # Arista's ``name`` clause is whitespace-tokenised — a space in
    # the name causes the tokenizer to treat the trailing word as an
    # unrecognized argument and rejects the line at commit time.  The
    # vendor docs (``EOS User Manual / Virtual LANs (VLANs)``,
    # https://www.arista.com/en/um-eos/eos-virtual-lans-vlans) state
    # explicitly that spaces are not permitted; AVD's style guide
    # uses underscores as the separator (e.g. ``corporate_100``).
    # We sanitise cross-vendor-sourced VLAN names by replacing every
    # whitespace run with a single underscore so canonical names like
    # OPNsense's ``USER VLAN`` render as ``USER_VLAN``.  Single-token
    # names (the same-vendor round-trip case) emit unchanged.
    # Finding #17 in user_smoke_findings.md (post-fix re-paste).
    if tree.vlans:
        out.extend(
            f"! {said}" for said in _SERVICE.left_in(tree.vlans, tree.source_vendor)
        )
        for vlan in tree.vlans:
            out.append(f"vlan {vlan.id}")
            if vlan.name:
                safe_name = re.sub(r"\s+", "_", vlan.name.strip())
                out.append(f"   name {safe_name}")
            out.extend(f"   {line}" for line in _SERVICE.lines(vlan, tree.source_vendor))
        out.append("!")

    # --- Interfaces ---
    # Build LAG mode lookup so member interfaces can emit the
    # matching ``channel-group N mode <mode>`` line.  Arista LAGs
    # live on the member side — the canonical tree carries
    # `lag_member_of` on each member + a `CanonicalLAG` record in
    # `tree.lags`; render needs both.
    #
    # Cross-vendor LAG-name normalisation: a Junos source renders
    # ``ae<N>`` as the canonical LAG name; Arista syntax requires
    # ``Port-Channel<N>``.  Without translation the render emits
    # ``interface ae1`` stubs that EOS rejects, AND the
    # ``channel-group`` line below skips emission because
    # ``iface.lag_member_of='ae1'`` doesn't match the
    # ``Port-Channel<N>`` regex.  Both paths now route through
    # :func:`_normalise_lag_name_to_arista` so canonical names from
    # Junos (``ae0``), MikroTik (``bond1``), Aruba (``trk1``), etc.
    # land as ``Port-Channel<N>`` in the rendered output.  Verified
    # against the Arista EOS User Manual ("Channel groups" chapter)
    # which mandates ``Port-Channel<N>``; ``Port-channel`` (lower-
    # case c) is the Cisco IOS syntax and would not parse on EOS.
    lag_mode_by_name = {lag.name: (lag.mode or "active") for lag in tree.lags}
    lag_name_to_arista: dict[str, str] = {}
    for lag in tree.lags:
        normalised = _normalise_lag_name_to_arista(lag.name)
        if normalised is not None:
            lag_name_to_arista[lag.name] = normalised
            # Mode lookup must follow the foreign->native rename so
            # the ``channel-group`` emit can find the LAG mode by the
            # post-rename ``Port-Channel<N>`` key as well.
            lag_mode_by_name[normalised] = lag.mode or "active"

    # --- empty-stub elision policy (issue #8 in
    #     user_smoke_findings.md, mirrors Junos commit 0fdf7e9) ---
    #
    # Cross-vendor renders into Arista used to leak foreign-vendor
    # port names like OPNsense's ``igc0`` / ``ixl0`` verbatim,
    # because the canonical tree preserves the source-side iface
    # name and our render walked every entry unconditionally.  The
    # result was a stanza-cluster of empty ``interface igc0\n!``
    # lines which EOS will reject at commit time (igc0 is not a
    # known interface on any Arista platform).
    #
    # Tiered policy: skip empty stubs UNLESS one of the following
    # justifies keeping the bare line —
    #
    #   (a) the iface carries renderable content (description,
    #       IPs, MTU, switchport, LAG membership, disabled, VRF
    #       binding),
    #   (b) the name matches an Arista-native physical port shape
    #       (``Ethernet<N>`` / ``Loopback<N>`` / ``Vlan<N>`` /
    #       ``Management<N>`` / ``Port-Channel<N>``) — preserves
    #       same-vendor round-trip stability for operator-style
    #       empty-port stubs,
    #   (c) the iface is referenced from elsewhere — VRF binding
    #       (``iface.vrf`` set) demands the line so EOS's commit-
    #       time validator finds the interface, and vlan member
    #       lists (``CanonicalVlan.tagged_ports`` /
    #       ``untagged_ports``) keep the L2 graph intact.
    vlan_member_names: set[str] = set()
    for v in tree.vlans:
        for name in v.tagged_ports:
            vlan_member_names.add(name)
        for name in v.untagged_ports:
            vlan_member_names.add(name)

    # Interfaces with a native VLAN in some record: no other record of
    # theirs is written the form for "no VLAN untagged".
    stated = native_vlan_stated(tree.interfaces)
    # A VRRP group tracks an OBJECT, and the object an interface's line
    # protocol: each interface a group tracks by a decrement is given
    # one, before the interfaces whose groups name it.
    track_objects = _track_objects(tree)
    for tracked, name in track_objects.items():
        out.append(f"track {name} interface {tracked} line-protocol")
    if track_objects:
        out.append("!")
    interfaces = [*tree.interfaces, *synth_svis]
    # "All forms of the vrf command remove all IP addresses associated
    # with the configuration mode interface" (Arista, EOS User Manual,
    # read as a search excerpt), those of an earlier stanza too, so it is
    # in the first stanza of a name that is not a switched port's.
    two_vrfs = two_vrfs_by_name(interfaces)
    units = ports_of_units(
        vrf_on_its_first_record(interfaces), _is_a_port, says_routed=_routed,
    )
    for iface in units.interfaces:
        has_renderable_attr = (
            bool(iface.description)
            or bool(iface.ipv4_addresses)
            or bool(iface.ipv6_addresses)
            or iface.dhcp_client
            or bool(iface.dhcp_client_v6)
            or bool(iface.tunnel_type)
            or bool(_tunnel_end_lines(iface))
            or one_mtu_written(iface) is not None
            or not iface.enabled
            or iface.switchport_mode is not None
            or iface.access_vlan is not None
            or iface.dot1q_vlan is not None  # GAP 7: routed-subif tag
            or bool(iface.trunk_allowed_vlans)
            or iface.trunk_native_vlan is not None
            or bool(iface.lag_member_of)
            # Wave B: VRRP groups on a routed SVI / port count as
            # renderable content; without this the empty-stub eliser
            # would drop a ``Vlan10`` whose only L3 surface is a
            # VRRP group, taking the redundancy intent with it.
            or bool(iface.vrrp_groups)
        )
        is_native_port = bool(
            _IS_ARISTA_PHYSICAL_PORT_RE.match(iface.name)
        )
        is_referenced = (
            bool(iface.vrf) or iface.name in vlan_member_names
            or iface.name.lower() in two_vrfs
        )
        if (
            not has_renderable_attr
            and not is_native_port
            and not is_referenced
        ):
            # Foreign-vendor empty stub (e.g. OPNsense ``igc0``
            # leaking through a cross-vendor render).  Skip.
            continue

        out.append(f"interface {iface.name}")
        if iface.description:
            out.append(f"   description {iface.description}")
        routed = _routed(iface)
        if _says_no_switchport(iface, units.routed):
            out.append("   no switchport")
        out.extend(on_a_switched_port(iface, units, indent="   "))
        # GAP 7: routed sub-interface 802.1Q tag.  The EOS form REQUIRES
        # the ``vlan`` keyword (``encapsulation dot1q vlan N``) — the bare
        # ``dot1q N`` form is rejected by EOS (verified vs an independent
        # Batfish parse).
        # A sub-interface of two tags writes its inner one on the same
        # line (FlexEncap TOI: ``encapsulation dot1q vlan 10 inner 20``).
        if iface.dot1q_vlan is not None:
            inner = (
                f" inner {iface.dot1q_inner_vlan}"
                if iface.dot1q_inner_vlan is not None else ""
            )
            out.append(
                f"   encapsulation dot1q vlan {iface.dot1q_vlan}{inner}"
            )
        # GAP 6: per-interface VRF membership.  Must emit BEFORE
        # ``ip address`` so EOS correctly binds the IP into the
        # VRF's routing table.
        out.extend(two_vrfs_lines(
            iface.name, two_vrfs.pop(iface.name.lower(), ()), "vrf", "   ", clears=True,
        ))
        if iface.vrf:
            out.append(f"   vrf {iface.vrf}")
        if iface.switchport_mode == "access":
            out.append("   switchport mode access")
            if iface.access_vlan is not None:
                out.append(
                    f"   switchport access vlan {iface.access_vlan}"
                )
        elif iface.switchport_mode == "trunk":
            out.append("   switchport mode trunk")
            # Phase 4b Wave 7c-C: ``switchport trunk native vlan <N>``
            # — without this, a Cisco IOS-XE source carrying
            # ``switchport trunk native vlan 10`` round-trips through
            # Arista with the native-VLAN signal silently dropped.
            # ``project_switchport_to_vlan`` then sees the trunk
            # member only in tagged_ports (not as the untagged
            # native), corrupting the VLAN-centric port lists on
            # every cross-vendor pass.  Arista EOS syntax mirrors
            # Cisco IOS-XE here (Arista EOS User Manual,
            # "Switchport Configuration" — ``switchport trunk native
            # vlan <vlan-id>``).
            # No native line for VLAN 1 on a trunk whose list holds
            # it: that is the platform's default, and no real capture
            # prints the line.  A native VLAN the list leaves out is
            # written whatever its id (stated, and not carried).
            native_vlan = switchport_trunk_native_value(
                "arista_eos", iface.trunk_allowed_vlans,
                iface.trunk_native_vlan,
            )
            if native_vlan is not None:
                out.append(f"   switchport trunk native vlan {native_vlan}")
            elif iface.name not in stated and wants_no_untagged_vlan(
                "arista_eos", iface.trunk_allowed_vlans,
                iface.trunk_native_vlan,
            ):
                # No VLAN untagged, on a list that holds VLAN 1, which
                # a trunk with no native line has for its native VLAN.
                # ``tag`` takes the place of the id: the port then
                # drops all untagged frames (Arista's sentence, on the
                # vendor reference's VLAN page; what it sends for VLAN
                # 1 is not on Arista's page).
                out.append("   switchport trunk native vlan tag")
            # The list means what it says.  No VLAN is ``none``.
            # Every VLAN is no line at all: it is the default, and
            # EOS's own form for it is the absence of the statement.
            # Any other list is written as ranges, as EOS prints it
            # (``2-4094``): id by id, as it was up to 0.8.2, a list of
            # thousands of ids was one line of some 19,000 characters.
            vlist = switchport_trunk_allowed_value(
                "arista_eos", iface.trunk_allowed_vlans, coalesce=True,
            )
            if vlist is not None:
                out.append(f"{_ALLOWED_VLAN_LEAD}{vlist}")
            # An access line on a trunk: EOS keeps it without acting
            # on it, and so does the output.
            out.extend(kept_access_line(iface.access_vlan, indent="   "))
        elif iface.switchport_mode == "dot1q-tunnel":
            # A Q-in-Q port: its access VLAN is its outer VLAN.
            out.append("   switchport mode dot1q-tunnel")
            if iface.access_vlan is not None:
                out.append(f"   switchport access vlan {iface.access_vlan}")
        elif a_mode_not_written("arista_eos", iface.switchport_mode):
            out.append("   ! review: " + mode_not_written_review("EOS", iface))
        if iface.switchport_mode != "trunk" and not routed:
            # Trunk lines on a port that is not a trunk: EOS keeps
            # them without acting on them, and so does the output.
            out.extend(kept_trunk_lines(
                iface.trunk_allowed_vlans, iface.trunk_native_vlan,
                indent="   ", coalesce=True,
                as_a_trunk=its_list_is_a_trunks(iface.switchport_mode),
            ))
        # ``ip address dhcp``: the interface takes its address from a
        # DHCP server (Arista's AVD writes it as the interface's ``ip
        # address`` line).  Beside a static address it is said, not
        # written: no page found says that EOS keeps both, unless an
        # EOS config stated them.  Up to 0.8.2 both were written, in a
        # job that said nothing.
        if iface.dhcp_client:
            if iface.ipv4_addresses and not same_platform(tree.source_vendor, "arista_eos"):
                out.append("   ! review: " + review(
                    client_beside_an_address("ip address dhcp"),
                    f"interface {iface.name}",
                ))
            else:
                out.append("   ip address dhcp")
        # The classic VARP form: a gateway beside the interface's own
        # address is ``ip virtual-router address``, written after the
        # interface's addresses (Arista's AVD writes it there, one
        # line a value).  Up to 0.8.2 it was written ``ip address
        # virtual`` beside the own address, which reads back as two
        # addresses.
        gateways: list[str] = []
        for addr in iface.ipv4_addresses:
            if (
                addr.ip and addr.virtual_gateway_address
                and addr.virtual_gateway_address != addr.ip
            ):
                line = f"   ip address {addr.ip}/{addr.prefix_length}"
                out.append(line + (" secondary" if addr.is_secondary else ""))
                gateways.append(f"   ip virtual-router address {addr.virtual_gateway_address}")
                continue
            # Wave C VARP: a gateway that IS the interface's own
            # address (``ip address virtual`` itself, an NX-OS or
            # IOS-XE anycast SVI) is ``ip address virtual
            # <vip>/<prefix>``, and nothing beside it: Arista's manual
            # makes it the interface's primary address too, and asks
            # that the interface's other IPv4 addresses be removed
            # first.  Up to 0.8.2 ``ip address <own>`` followed it.  A
            # gateway beside a DIFFERENT own address is the classic form
            # above.
            #
            # The ``secondary`` trailer survives the round-trip — the
            # parse path sets ``is_secondary`` on second-and-later
            # VARP records on the same SVI; the render path emits the
            # trailer with the same precedence.
            if addr.virtual_gateway_address:
                line = (
                    f"   ip address virtual "
                    f"{addr.virtual_gateway_address}/{addr.prefix_length}"
                )
                if addr.is_secondary:
                    line += " secondary"
                out.append(line)
            else:
                plain_line = (
                    f"   ip address {addr.ip}/{addr.prefix_length}"
                )
                if addr.is_secondary:
                    plain_line += " secondary"
                out.append(plain_line)
        # The interface serves the DHCP subnet it holds an address of.
        if iface.name.lower() in dhcp.serving:
            out.append("   dhcp server ipv4")
        # GAP-EVPN-3: IPv6 addresses.  Link-local form re-emits
        # the explicit ``link-local`` keyword; global form emits
        # plain ``ipv6 address X/Y``.  Wave C IPv6 VARP (EOS 4.30+)
        # mirrors the v4 shape — ``virtual_gateway_address``-bearing
        # records emit ``ipv6 address virtual``.
        for v6 in iface.ipv6_addresses:
            if (
                v6.ip and v6.virtual_gateway_address
                and v6.virtual_gateway_address != v6.ip
                and v6.scope != "link-local"
            ):
                out.append(f"   ipv6 address {v6.ip}/{v6.prefix_length}")
                gateways.append(f"   ipv6 virtual-router address {v6.virtual_gateway_address}")
                continue
            if v6.virtual_gateway_address:
                line = (
                    f"   ipv6 address virtual "
                    f"{v6.virtual_gateway_address}/{v6.prefix_length}"
                )
                if v6.is_secondary:
                    line += " secondary"
                out.append(line)
                # A link-local address of its own beside another gateway.
                if v6.ip and v6.ip != v6.virtual_gateway_address:
                    primary_line = (
                        f"   ipv6 address {v6.ip}/{v6.prefix_length}"
                    )
                    if v6.scope == "link-local":
                        primary_line += " link-local"
                    out.append(primary_line)
            elif v6.scope == "link-local":
                out.append(
                    f"   ipv6 address {v6.ip}/{v6.prefix_length} link-local"
                )
            else:
                out.append(
                    f"   ipv6 address {v6.ip}/{v6.prefix_length}"
                )
        out.extend(sorted(gateways, key=lambda g: g.startswith("   ipv6")))
        # --- Classic VRRP (Wave B) ---------------------------------
        # Multi-line emission, one ``vrrp <gid> <subcommand>`` line per
        # canonical attribute.  The per-group ``mode`` is honoured —
        # only ``mode="vrrp"`` groups emit on EOS; ``hsrp`` / ``carp``
        # source modes drop to a review comment so a cross-vendor
        # render doesn't silently lose the redundancy intent.  See
        # ``docs/v0.2.0-planning/01-vrrp-canonical/03-parse-render-
        # touchpoints.md`` § "2. arista_eos" for emit-side reference.
        for group in iface.vrrp_groups:
            if group.mode != "vrrp":
                out.append("   ! review: " + review(
                    f"vrrp_groups[{group.group_id}].mode={group.mode!r} has "
                    f"no Arista EOS equivalent (EOS supports IETF VRRP only)",
                    f"interface {iface.name}",
                ))
                continue
            out.extend(_vrrp_group_lines(group, iface.name, track_objects))
        # An IPv6 address the network gives.  Arista's manual has
        # ``ipv6 address [address | prefix | auto-config]``: SLAAC is a
        # word of its own spelling, and there is no DHCPv6 client, so one
        # is written only where an EOS config stated it.  Other
        # dhcp_client_v6 values (track6 / 6rd / 6to4 — OPNsense-specific)
        # drop to a review comment as well.
        if iface.dhcp_client_v6 == "slaac":
            out.append("   ipv6 address auto-config")
        elif iface.dhcp_client_v6 == "dhcp6" and same_platform(tree.source_vendor, "arista_eos"):
            out.append("   ipv6 address dhcp")
        elif iface.dhcp_client_v6 == "dhcp6":
            out.append("   ! review: " + review(
                "takes its IPv6 address from a DHCPv6 server on the source; "
                "Arista's manual has no DHCPv6 client, so give it an address "
                "or `ipv6 address auto-config`",
                f"interface {iface.name}",
            ))
        elif iface.dhcp_client_v6:
            out.append("   ! review: " + review(
                f"dhcp_client_v6={iface.dhcp_client_v6} has no Arista EOS "
                f"equivalent",
                f"interface {iface.name}",
            ))
        # Tunnel-mode discriminator on ``Tunnel<N>`` stanzas.  What
        # EOS takes for a tunnel with no mode line is not established
        # (no Arista page says), so a tunnel the tree holds no kind for
        # is written with none under a review line -- unless the tree
        # is EOS's own, whose parser reads no mode line as no kind, and
        # a stanza written as it was read is no claim.
        if iface.interface_type == "ianaift:tunnel":
            tt = iface.tunnel_type.lower()
            if not tt:
                if not same_platform(tree.source_vendor, "arista_eos"):
                    out.append("   ! review: " + review(
                        tunnel_of_no_kind("Arista EOS"),
                        f"interface {iface.name}",
                    ))
            elif tt == "gre":
                out.append("   tunnel mode gre")
            elif tt == "ipip":
                out.append("   tunnel mode ipip")
            elif tt == "ipsec":
                out.append("   tunnel mode ipsec")
            elif tt == "vxlan":
                out.append("   tunnel mode vxlan")
            elif tt == "eoip":
                out.append("   ! review: " + review(
                    "tunnel_type=eoip has no Arista EOS equivalent "
                    "(MikroTik-only)",
                    f"interface {iface.name}",
                ))
        # A tunnel's two ends, after its mode, as Arista's AVD writes
        # them (:func:`_tunnel_end_lines`).
        out.extend(_tunnel_end_lines(iface))
        # LAG membership: ``channel-group N mode <mode>`` on member
        # Ethernet interfaces.  Arista (like Cisco IOS) puts this
        # on the child side, not the Port-Channel stanza.
        #
        # Cross-vendor sources may carry foreign LAG names on
        # ``iface.lag_member_of`` (Junos ``ae1``, Aruba ``trk1``).
        # Route through :func:`_normalise_lag_name_to_arista` so the
        # channel-group ID is recovered in those cases.  Without the
        # rename the regex below failed and the membership line was
        # silently dropped — the symptom that closed the
        # ``ksator_qfx5100`` cell of the Phase 4 Junos→Arista mesh.
        if iface.lag_member_of:
            chan_id = lag_channel(iface.lag_member_of)
            if chan_id is not None:
                mode = lag_mode_by_name.get(
                    f"Port-Channel{chan_id}", "active",
                )
                # Normalise canonical mode strings to EOS CLI tokens.
                # EOS has no active-backup bond: a static aggregate,
                # said in a review line (netcanon.migration._bonds).
                if mode in ("static", ACTIVE_BACKUP):
                    mode_token = "on"
                elif mode == "passive":
                    mode_token = "passive"
                else:
                    mode_token = "active"
                out.append(
                    f"   channel-group {chan_id} mode {mode_token}"
                )
                if mode == ACTIVE_BACKUP:
                    out.append(
                        f"   ! {active_backup_review(f'Port-Channel{chan_id}')}"
                    )
        # One MTU here: the IP MTU where the tree states no payload.
        mtu = one_mtu_written(iface)
        if mtu is not None:
            smaller = smaller_mtu_review(
                "arista_eos", mtu, kind=classify_port_name(iface.name).kind,
            )
            if smaller:
                out.append("   ! review: " + review(smaller, f"interface {iface.name}"))
            out.append(f"   mtu {mtu_that_fits('arista_eos', mtu)}")
        if not iface.enabled:
            out.append("   shutdown")
        out.append("!")

    # --- LAGs (channel-group lines live on member interfaces; we
    #     also emit ``interface Port-ChannelN`` stubs so the
    #     config is self-consistent) ---
    #
    # Translate canonical LAG name to ``Port-Channel<N>`` so the
    # stub emit matches the channel-group binding above.  Without
    # the rename the renderer emitted ``interface ae1`` which EOS
    # rejects (``ae`` is not a known interface family on Arista);
    # the cross-vendor finding-table flagged this as a B-bucket
    # rename for Junos→Arista in
    # ``phase4_findings_juniper_junos.md``.  Honouring the rename
    # here turns the cell into a true ALIGNED on
    # ``interfaces[].lag_member_of``.
    existing_names = {i.name for i in tree.interfaces}
    for lag in tree.lags:
        rendered_name = lag_name_to_arista.get(lag.name, lag.name)
        if rendered_name in existing_names:
            continue
        out.append(f"interface {rendered_name}")
        out.append("!")

    # --- Vxlan1 (GAP 6) — EOS carries VLAN-to-VNI + VRF-to-L3-VNI
    #     mappings inside a single ``interface Vxlan1`` stanza.
    #     GAP-EVPN-2: source-interface + udp-port come from the
    #     CanonicalVxlan records (per-switch values stamped on
    #     every VNI mapping at parse-time).  A source no record
    #     states is not invented: a review line stands where it
    #     would go (``no_vtep_source``).  The UDP port falls back
    #     to 4789, the IANA port, when no record carries another.
    has_l3_vnis = any(
        ri.l3_vni is not None for ri in tree.routing_instances
    )
    if tree.vxlan_vnis or has_l3_vnis:
        src_iface = ""
        for v in tree.vxlan_vnis:
            if v.source_interface:
                src_iface = v.source_interface
                break
        udp_port = 4789
        for v in tree.vxlan_vnis:
            if v.udp_port and v.udp_port != 4789:
                udp_port = v.udp_port
                break
        for v in tree.vxlan_vnis:
            why = vni_vlan_not_stated(v)
            if why:
                out.append(f"! review: {why}")
        out.append("interface Vxlan1")
        if src_iface:
            out.append(f"   vxlan source-interface {src_iface}")
        else:
            out.append(no_vtep_source(
                "   ", "vxlan source-interface",
                vtep_source_address_of(tree.vxlan_vnis),
            ))
        out.append(f"   vxlan udp-port {udp_port}")
        for v in tree.vxlan_vnis:
            out.append(f"   vxlan vlan {v.vlan_id} vni {v.vni}")
        for ri in tree.routing_instances:
            if ri.l3_vni is not None:
                out.append(f"   vxlan vrf {ri.name} vni {ri.l3_vni}")
        out.append("!")

    # --- router bgp blocks (GAP 6 + GAP-EVPN-1) — emit
    #     ``router bgp <asn>`` carrying:
    #       * ``vrf <name> / rd / route-target ...`` for L3 VRFs
    #         (instance_type == "vrf")
    #       * ``vlan <vid> / rd / route-target ...`` for per-VLAN
    #         EVPN MAC-VRF bindings (instance_type == "mac-vrf",
    #         GAP-EVPN-1).  vid is read back from the instance's
    #         name (``vlan_of_an_instance``).
    #     ASN defaults to a placeholder since CanonicalIntent
    #     doesn't model BGP config beyond what VRFs need;
    #     operators re-emit as needed.
    ris_with_bgp_meta = [
        ri for ri in tree.routing_instances
        if ri.route_distinguisher or ri.rt_imports or ri.rt_exports
    ]
    if ris_with_bgp_meta:
        # Build a name→vlan_id lookup for the MAC-VRF emit path.
        vid_by_name = {
            v.name: v.id for v in tree.vlans if v.name
        }
        out.append("router bgp 65000")
        states_vxlan = has_l3_vnis or bool(tree.vxlan_vnis)
        for ri in ris_with_bgp_meta:
            out.append("   !")
            if ri.instance_type == "mac-vrf":
                vid = vlan_of_an_instance(ri.name, vid_by_name)
                if vid is None:
                    # Junos names a MAC-VRF as it likes, and one can
                    # hold several VLANs.
                    place = f"routing instance {ri.name}"
                    out.append("   ! review: " + review(
                        f"{place} is a MAC-VRF of the source, and no VLAN "
                        f"of this config has its name; EOS states the rd and "
                        f"the route targets of a MAC-VRF under `vlan <id>`, "
                        f"so they are not written: add them under each VLAN "
                        f"of it", place,
                    ))
                    continue
                out.append(f"   vlan {vid}")
            else:
                out.append(f"   vrf {ri.name}")
            if ri.route_distinguisher:
                out.append(f"      rd {ri.route_distinguisher}")
            out.extend(_route_target_lines(ri, states_vxlan))
            if ri.instance_type == "mac-vrf":
                # ``redistribute learned`` is the canonical EOS
                # default for MAC-VRF blocks — emit it so a
                # round-trip of a fresh-from-Arista MAC-VRF
                # continues to advertise locally-learned MACs.
                out.append("      redistribute learned")
        out.append("!")

    # --- VARP system-wide MAC (Wave C anycast-gateway) ---
    # ``ip virtual-router mac-address <MAC>`` — top-level, one per
    # chassis.  Anchors EVERY VARP virtual-IP emitted from the
    # interface stanzas above.  Cross-vendor renders from sources
    # that carry per-IP MAC overrides (Junos) into Arista hoist the
    # first non-empty ``virtual_gateway_mac`` to the top-level field
    # at parse-time (NOT done here — render only reads
    # ``tree.anycast_gateway_mac``).  The order matches the Batfish
    # real-capture fixture (line ~201 / ~286): after the Vxlan
    # stanza, before static routes.
    if tree.anycast_gateway_mac:
        out.append(
            f"ip virtual-router mac-address {tree.anycast_gateway_mac}"
        )
        out.append("!")

    # --- Static routes ---
    if tree.static_routes:
        has_v4 = has_v6 = False
        for route in tree.static_routes:
            # The next hop is a gateway IP OR an interface (``Null0`` /
            # ``Ethernet1`` — an interface/connected route).  EOS emits both
            # as ``ip route <dest> <next-hop>``.  Skip only when NEITHER is
            # populated (never emit a dangling ``ip route <dest>``).
            target = route.gateway or route.interface
            if not target:
                continue
            # Two-token next-hop ``<iface> <gateway>`` (egress interface plus
            # an explicit forwarding address): emit BOTH, interface first, per
            # the ``ip route <prefix> <iface> <gateway>`` grammar — else a
            # route carrying both fields drops the interface (HEAD-review
            # L1-1 render half).
            if route.interface and route.gateway:
                target = f"{route.interface} {route.gateway}"
            # Per-VRF routes carry the ``vrf <name>`` qualifier between the
            # ``ip route`` / ``ipv6 route`` keyword and the destination.
            # Without this, a donor-carried ``route.vrf`` (e.g. a cisco
            # ``ip route vrf MGMT ...`` source) rendered into the GLOBAL
            # table — a wrong-VRF emission, worse than a drop.
            vrf_prefix = f"vrf {route.vrf} " if route.vrf else ""
            # The administrative distance trails the next-hop (``ip route
            # <dest> <next-hop> <distance>``).  Emitted only when the
            # canonical metric is set, so distance-less routes stay clean.
            metric_suffix = f" {route.metric}" if route.metric else ""
            # EOS keys the address family off the keyword: IPv6 destinations
            # use ``ipv6 route`` (emitting ``ip route <v6>`` is invalid CLI).
            if ":" in (route.destination or ""):
                out.append(
                    f"ipv6 route {vrf_prefix}{route.destination} "
                    f"{target}{metric_suffix}"
                )
                has_v6 = True
            else:
                out.append(
                    f"ip route {vrf_prefix}{route.destination} "
                    f"{target}{metric_suffix}"
                )
                has_v4 = True
        out.append("!")
        if has_v4:
            out.append("ip routing")
        if has_v6:
            out.append("ipv6 unicast-routing")
        out.append("!")

    out.append("end")
    return "\n".join(out) + "\n"


def refuses_snmpv3_user(user, source_vendor: str) -> bool:
    """Whether an SNMPv3 user is written as a review line in place of
    the user, because a key of it cannot be used on Arista EOS
    (:mod:`netcanon.migration._usm_keys`).

    The renderer asks it, and the codec's
    :meth:`~netcanon.migration.codecs.base.CodecBase.refuses_snmpv3_user`
    asks it of the same tree for the job's warning.
    """
    return bool(user.auth_protocol or user.priv_protocol) and not user_usm_is_migratable(
        user, source_vendor, "arista_eos",
    )
