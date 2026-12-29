"""
Render path for Cisco IOS-XE CLI (``running-config`` form).

Public function: :func:`render_intent` — :class:`CanonicalIntent`
in, IOS-XE ``show running-config`` text out.

Bidirectional codec — pairs with :func:`parse_intent` from
:mod:`.parse` for round-trip.

Coverage spans every Tier-1 + Tier-2 canonical surface this codec
also parses on the source side: hostname / domain / DNS / NTP /
syslog / interfaces (physical, SVI, Loopback, Port-channel, Tunnel) /
VLANs / static routes / DHCP pools / SNMP (v1/v2c + v3) / local users
/ RADIUS / VRFs / **VRRP groups** (single-line ``vrrp N ip X /
priority / preempt / track / description / timers / authentication``;
the blocks of version 3 where a group has an IPv6 virtual address) /
**SD-Access anycast-gateway** (per-SVI ``fabric forwarding mode
anycast-gateway`` + system-wide ``fabric forwarding
anycast-gateway-mac`` in dotted-triplet wire form).  Anything outside
the canonical surface (firewall ACLs, QoS policies, BGP/OSPF, IKEv2)
falls through silently — same convention as every other codec.

Output format mirrors the Cisco wire form an operator would paste
into a console: ``!``-delimited stanzas, dotted-decimal netmasks,
``no shutdown``/``shutdown`` on interfaces.  Ordering is intentionally
close to a real ``show running-config`` (banner / hostname / users /
VRFs / interfaces / VLANs / routing / SNMP / etc.) so the diff
against a real capture stays readable.

Extracted verbatim from ``codec.py`` during the parse/render split;
behaviour is identical to the prior in-class implementation.  The
codec module's ``render()`` method is now a one-line delegator to
:func:`render_intent`.

Internal helpers (``_prefix_to_mask``, ``_cidr_to_dest_mask``,
``_extract_lag_number``, ``_split_cisco_hash``,
``_vrf_address_families``) live here because they are
render-only.  The inverse parse helper
(``_mask_to_prefix``) lives in :mod:`.parse` and the two never
cross sibling boundaries.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any

from ..._bonds import ACTIVE_BACKUP, active_backup_review
from ..._derived_values import (
    is_derivation_keyword,
)
from ..._derived_values import (
    review_comment as derived_review_comment,
)
from ..._logins import format_remote_login_comment
from ..._naming import sanitise_hostname
from ..._one_value import (
    ADDRESSES,
    left_out,
    not_kept_to_the_end_of_a_line,
    one_value_tree,
    splits,
)
from ..._radius_secrets import (
    IOSXE_ENVELOPE,
    radius_secret_is_migratable,
    unwrap_native_secret,
)
from ..._radius_secrets import (
    format_review_comment as format_radius_review_comment,
)
from ..._roles import same_platform
from ..._said import review, review_line
from ..._time_zones import clock_timezone_lines
from ..._user_secrets import (
    classify_hash,
    format_empty_hash_comment,
    format_review_comment,
    holds_no_secret,
    is_migratable,
)
from ..._usm_keys import (
    PLAINTEXT,
    aes_cipher,
    aes_key_fit,
    classify_usm_key,
    protocols_lacked,
    unstated_cipher,
    user_usm_is_migratable,
    user_usm_kind,
)
from ..._vrrp_keys import typed_key, why_not_written
from ...canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalLAG,
    CanonicalRoutingInstance,
)
from ...limits import ticked
from .._helpers import (
    ONE_HOST_LINE_IOS,
    TRAP_ONLY_IOS,
    TRUNK_ALL,
    _coalesce_vlan_ids,
    _is_link_local_v6,
    _prefix_to_mask,
    a_few_named,
    charge_id_lines,
    client_beside_an_address,
    every_native_vlan_tagged,
    ip_mtu_written,
    is_a_numbered_tunnel,
    its_list_is_a_trunks,
    native_vlan_stated,
    no_trap_community,
    no_vtep_source,
    replication_not_known,
    replication_of_an_l3_vni,
    second_host_line_said,
    switchport_modes,
    switchport_trunk_allowed_value,
    switchport_trunk_native_value,
    trap_only_community,
    trunk_list_says,
    tunnel_written_as_gre,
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
from .._hsrp import V1_GROUP_MAX
from .._layer_two_ports import ports_in_no_vrf
from .._management_vrf import ManagementVrfs
from .._vlan_service import SHUTDOWN, SUSPEND, ServiceForms
from ..base import RenderError
from .dhcp_pools import render_pools
from .routed_ports import routed_lines
from .vlan_names import names_left_out

#: The line that carries a port's allowed list, up to its first id
#: (or the word that stands for the list: ``none``, ``all``).
_ALLOWED_VLAN_LEAD = " switchport trunk allowed vlan "

#: Written where a native line would be, on a trunk that carries no
#: VLAN untagged and whose list holds VLAN 1, in an output that cannot
#: say ``vlan dot1q tag native`` of every trunk
#: (:func:`.._helpers.every_native_vlan_tagged`).  What it says of
#: IOS-XE is Cisco's (the vendor reference's VLAN page): the native
#: VLAN is VLAN 1 by default, and the global line tags the native VLAN
#: on all 802.1Q trunk ports.
_NO_UNTAGGED_REVIEW = (
    "this trunk carries no VLAN untagged in the translated "
    "config; on IOS-XE a trunk with no native line has native VLAN 1, "
    "and this one's allowed list holds VLAN 1; vlan dot1q tag native "
    "would tag it, and tags the native VLAN of every 802.1Q trunk of "
    "the switch -- check what this port is to carry untagged"
)

#: Each canonical SNMPv3 authentication protocol IOS-XE has, as the
#: ``snmp-server user`` syntax line names it after ``auth``: ``md5``,
#: ``sha`` (SHA-1) and, from 17.10.1a, ``sha-2`` with a size of 256, 384
#: or 512 (Cisco, SNMP Configuration Guide, IOS XE 17).  There is no
#: SHA-224.  An IOS-XE release before 17.10.1a takes no ``sha-2``.
_SNMPV3_AUTH = {
    "md5": "md5", "sha": "sha",
    "sha256": "sha-2 256", "sha384": "sha-2 384", "sha512": "sha-2 512",
}

#: Each canonical SNMPv3 privacy protocol IOS-XE has, as the syntax line
#: names it after ``priv``: ``des``, ``3des`` and ``aes`` with a size of
#: 128, 192 or 256 (the same page).
_SNMPV3_PRIV = {
    "des": "des", "3des": "3des",
    "aes": "aes 128", "aes128": "aes 128",
    "aes192": "aes 192", "aes256": "aes 256",
}

#: The privacy protocols IOS-XE pairs with a SHA-2 hash: "The SHA-2
#: authentication level only supports AES" (the same page, a note under
#: ``snmp-server user``).
_SHA2_PRIV = frozenset({"aes", "aes128", "aes192", "aes256"})


def snmpv3_protocols_lacked(user: Any) -> list[str]:
    """Each protocol of an SNMPv3 *user* IOS-XE cannot write it with, as a
    review line names it (``sha224 authentication``), and the pairing it
    refuses (``des encryption with SHA-2``).

    The renderer writes such a user as a review line and not as a record
    with another protocol in its place: a key derived with another hash
    matches no manager, and a user encrypted with another cipher is not
    the user the source holds.
    """
    lacked = protocols_lacked(user, _SNMPV3_AUTH, _SNMPV3_PRIV)
    auth = _SNMPV3_AUTH.get((user.auth_protocol or "").lower(), "")
    priv = aes_cipher(user.priv_protocol)
    if (
        not lacked and auth.startswith("sha-2")
        and priv and priv not in _SHA2_PRIV
    ):
        lacked.append(f"{priv} encryption with SHA-2")
    return lacked


#: "no other interfaces can join this VRF" (Cisco, *Cisco Catalyst 8400
#: Series Edge Platforms Software Configuration Guide*, "Using the
#: Management Ethernet Interface", on ``Mgmt-intf``; read as a search
#: excerpt: the page came with no text).  No page was found that says it
#: of a Catalyst switch's ``Mgmt-vrf``, or that another interface can.
_MANAGEMENT_VRFS = ManagementVrfs(
    "IOS-XE",
    lambda name: name.lower() in {
        "gigabitethernet0/0", "gigabitethernet0", "fastethernet0", "fastethernet1",
    },
    closed={"Mgmt-intf": "by Cisco's guide to the Catalyst 8400"},
    open=frozenset({"Mgmt-vrf"}),
)


def _vrf_address_families(tree: Any) -> dict[str, set[str]]:
    """Each VRF an interface or a static route of *tree* is in, and
    the address families (``ipv4``, ``ipv6``) they use there.

    An address on an interface bound to a VRF "requires that the
    address family corresponding to the address type is active for
    that VRF" (Cisco, "MPLS VPN VRF CLI for IPv4 and IPv6 VPNs"),
    and ``vrf forwarding`` names a VRF that has to be defined.  An
    interface is counted for a family when it is given an address of
    it (``ip address dhcp``, ``ipv6 address dhcp`` and ``ipv6
    address autoconfig`` included), a route by its destination.  Its
    address can be in one record of it and its VRF in another.
    The VRFs are in the order they are first named.
    """
    of_name: dict[str, set[str]] = {}
    for iface in tree.interfaces:
        families = of_name.setdefault(iface.name.lower(), set())
        if iface.ipv4_addresses or iface.dhcp_client:
            families.add("ipv4")
        if iface.ipv6_addresses or iface.dhcp_client_v6 in ("dhcp6", "slaac"):
            families.add("ipv6")
    uses: dict[str, set[str]] = {}
    for iface in tree.interfaces:
        if iface.vrf:
            uses.setdefault(iface.vrf, set()).update(of_name[iface.name.lower()])
    for route in tree.static_routes:
        if route.vrf:
            uses.setdefault(route.vrf, set()).add(
                "ipv6" if ":" in (route.destination or "") else "ipv4",
            )
    return uses


#: ``state suspend`` and ``shutdown`` under a VLAN (Cisco, *LAN Switching
#: Command Reference* and the Catalyst 3850 VLAN commands, read as search
#: excerpts): ``shutdown`` for VLANs 2-1001 alone, and neither for VLAN 1
#: and the reserved 1002-1005.
_SERVICE = ServiceForms("cisco_iosxe_cli", "IOS-XE", {
    SUSPEND: ((2, 1001), (1006, 4094)), SHUTDOWN: ((2, 1001),),
})


def render_intent(tree: Any) -> str:  # noqa: C901
    """Render a :class:`CanonicalIntent` to IOS-XE
    ``show running-config`` text.

    Raises:
        RenderError: If *tree* is not a :class:`CanonicalIntent`.
    """
    if not isinstance(tree, CanonicalIntent):
        raise RenderError(
            "cisco_iosxe_cli: tree must be a CanonicalIntent.",
            yang_path="/",
        )

    # Materialise port-centric switchport state from VLAN-centric
    # membership lists.  Required for cross-vendor renders from
    # codecs that emit no per-port stanzas (Aruba AOS-S
    # ``vlan N / untagged 1/1-1/47`` form, OPNsense ``<vlans>``-
    # only).  Idempotent + additive — same-vendor round-trips
    # where interfaces are already populated are no-ops.
    from ...canonical.transforms import (
        project_vlan_to_switchport,
        synthesize_svis_from_vlan_l3,
    )
    project_vlan_to_switchport(tree)

    # A name that is not one word where IOS-XE reads one is written as
    # one, at every place it goes; an address is left out.  Both are
    # said.  Policy: :mod:`netcanon.migration._one_value`.
    tree, one_value_said = one_value_tree(
        tree, "IOS-XE",
        names=("hostname", "vlans[].name", "routing_instances[].name",
               "static_routes[].description"),
        addresses=ADDRESSES,
    )
    # A port of an instance that is no VRF is in none.
    tree, one_value_said = ports_in_no_vrf(tree, one_value_said)

    # A trunk that carries no VLAN untagged and whose list holds VLAN 1
    # is said so by the form Cisco documents for it on the Catalyst 9300
    # and the 9500 alike (the vendor reference's VLAN page) -- which
    # says it of EVERY trunk, and so is written only where it is true
    # of every one.  Elsewhere such a trunk has a review line.
    tag_every_native = every_native_vlan_tagged("cisco_iosxe_cli", tree.interfaces)
    stated = native_vlan_stated(tree.interfaces)

    # Inverse SVI fold: materialise ``interface Vlan<N>`` SVIs for VLANs
    # carrying L3 (``ipv4_addresses``) but with no sibling ``Vlan<N>``
    # interface — the shape a Junos ``irb`` + ``l3-interface`` source
    # produces.  Non-mutating (rendered alongside tree.interfaces, not
    # appended to the possibly-reused intent); empty for same-vendor
    # renders where the ``Vlan<N>`` interface is already present.
    synth_svis = synthesize_svis_from_vlan_l3(tree)

    # An allowed list is written out below as ranges (a trunk of
    # every VLAN has no line, and one of no VLAN the word): the
    # lines are counted here, before the first character.
    charge_id_lines(
        [*tree.interfaces, *synth_svis], _ALLOWED_VLAN_LEAD,
        codec="cisco_iosxe_cli", kept=lambda iface: True,
    )

    out: list[str] = []

    # --- header banner ---
    out.append("Building configuration...")
    out.append("")
    out.append("! Generated by netcanon translator (cisco_iosxe_cli)")
    out += [f"! {said}" for said in one_value_said]
    # Which ports are written as routed ones; and where nothing says
    # whether the target is a switch, the ports that need it on one.
    routed = routed_lines(tree, tree.interfaces)
    if routed.notice:
        out.append(f"! {routed.notice}")
    out.append("!")

    # --- service / system globals ---
    out.append("service timestamps debug datetime msec")
    out.append("service timestamps log datetime msec")
    out.append("!")
    if tree.hostname:
        # IOS-XE's hostname parser greedy-matches ``\S+`` and silently
        # drops the trailing tokens — ``hostname Quinta Router`` round-
        # trips as ``Quinta``.  Sanitise whitespace runs to ``_`` so the
        # wire form is consumable.  Single-token names unchanged;
        # cross-vendor concern flagged by mikrotik_routeros Phase 4b.
        out.append(f"hostname {sanitise_hostname(tree.hostname)}")
        out.append("!")
    if tree.timezone:
        out += clock_timezone_lines(tree.timezone, "IOS-XE")
        out.append("!")
    if tree.domain:
        out.append(f"ip domain name {tree.domain}")
        out.append("!")

    # --- local users ---
    # Cisco form: `username X privilege N secret <type> <hash>`.
    # Canonical ``hashed_password`` preserves whatever opaque hash the
    # source captured.  Same-vendor (Cisco→Cisco) round-trip carries
    # the type-5 / 8 / 9 marker through verbatim.  Cross-vendor hashes
    # (Arista sha512, OPNsense bcrypt $2y$, FortiGate ENC, ...) are
    # NOT consumable by IOS-XE's ``secret`` parser — IOS-XE only
    # accepts type 0 / 5 / 8 / 9.  Before this gate the renderer
    # leaked the literal foreign hash under ``secret 5`` (security
    # disclosure: the bcrypt hash leaks on the wire) AND tagged
    # bcrypt as md5crypt (wrong type marker).  We now consult the
    # shared :mod:`netcanon.migration._user_secrets` policy and emit
    # a comment-form ``review:`` line in IOS comment syntax (``! ``)
    # when the hash is unmigratable.  An account with no password is
    # a review line too: ``nopassword`` is Cisco's "No password is
    # required for this user to log in".
    for u in tree.local_users:
        if u.remote_login is not None:
            out.append(format_remote_login_comment(
                u, "exclamation", "Cisco IOS-XE",
            ))
            continue
        if holds_no_secret(u.hashed_password):
            out.append(format_empty_hash_comment(
                u.name, comment_syntax="exclamation",
                target_label="Cisco IOS-XE",
            ))
            continue
        if not is_migratable(
            u.hashed_password, "cisco_iosxe_cli",
        ):
            algorithm, _payload = classify_hash(u.hashed_password)
            out.append(
                format_review_comment(
                    u.name, algorithm, comment_syntax="exclamation",
                    target_label="Cisco IOS-XE",
                )
            )
            continue
        # A name or a typed password that holds white space is not one
        # word here (`username`: "Spaces and quotation marks are not
        # allowed"), and is never altered to fit: the account is left
        # out and said.  Policy: :mod:`netcanon.migration._one_value`.
        if splits(u.name) or (
            u.hashed_password
            and splits(_split_cisco_hash(u.hashed_password)[1])
        ):
            out.append(
                "! " + left_out(f"username {u.name}", "Cisco IOS-XE")
            )
            continue
        parts = [f"username {u.name}"]
        if u.privilege_level and u.privilege_level != 1:
            parts.append(f"privilege {u.privilege_level}")
        # No role is written: an IOS-XE account's rights are its
        # privilege level, and a role the source names is a name of
        # another platform (netcanon/migration/_roles.py; the
        # capability matrix declares the role lossy).
        hash_type, hash_val = _split_cisco_hash(u.hashed_password)
        parts.append(f"secret {hash_type} {hash_val}")
        out.append(" ".join(parts))
    if tree.local_users:
        out.append("!")

    # --- DNS / NTP / syslog ---
    for srv in tree.dns_servers:
        out.append(f"ip name-server {srv}")
    if tree.dns_servers:
        out.append("!")
    for srv in tree.ntp_servers:
        out.append(f"ntp server {srv}")
    if tree.ntp_servers:
        out.append("!")
    for srv in tree.syslog_servers:
        out.append(f"logging host {srv}")
    if tree.syslog_servers:
        out.append("!")

    # --- VRFs (CanonicalRoutingInstance → vrf definition) ---
    # Cisco IOS-XE syntax: ``vrf definition <name>`` with nested
    # rd / route-target / address-family stanzas.  A VRF an interface
    # or a route names and no instance declares (OS10 ``management``,
    # a fragment's ``vrf forwarding``) is defined after the declared
    # ones: IOS-XE refuses ``vrf forwarding`` to a VRF it does not
    # have.  Each VRF is given the address families its interfaces
    # and routes use (:func:`_vrf_address_families`) -- without one,
    # IOS-XE refuses an address of that family on an interface of the
    # VRF -- and ``ipv4`` also where route targets are written in it,
    # or nothing in the VRF says IPv6: a VRF of every other platform
    # carries IPv4 without a statement.
    vrf_families = _vrf_address_families(tree)
    declared = [vrf for vrf in tree.routing_instances if vrf.name]
    declared_names = {vrf.name for vrf in declared}
    undeclared = [
        CanonicalRoutingInstance(name=name)
        for name in vrf_families if name not in declared_names
    ]
    for vrf in [*declared, *undeclared]:
        families = vrf_families.get(vrf.name, set())
        said = written_as_a_vrf_said(
            vrf, f"vrf definition {vrf.name}", with_targets=True,
        )
        if said:
            out.append(f"! review: {said}")
        out.append(f"vrf definition {vrf.name}")
        if vrf.description:
            out.append(f" description {vrf.description}")
        # (#482) IOS-XE's auto-RD keyword is `rd-auto` (hyphenated,
        # 17.12.1+), NOT `rd auto`, and there is no
        # `route-target ... auto` CLI form at all -- the auto-RT is
        # implied by `vnid <n> evpn-instance`.  So a source that wrote
        # `rd auto` / `route-target both auto` (NX-OS, AOS-CX) produced
        # three lines here that IOS-XE cannot parse.  We drop the value
        # and name the native equivalent rather than emit `rd-auto`
        # ourselves: it is gated at 17.12.1 while this codec supports
        # 15.x onward, so emitting it would trade a wrong line on every
        # release for a wrong line on most of them.
        if vrf.route_distinguisher:
            if is_derivation_keyword(vrf.route_distinguisher):
                out.append(
                    " ! " + derived_review_comment(
                        "route-distinguisher",
                        "Cisco IOS-XE",
                        native_form="rd-auto (IOS-XE 17.12.1+)",
                        where=f"vrf definition {vrf.name}",
                    )
                )
            else:
                out.append(f" rd {vrf.route_distinguisher}")
        rt_imports = [
            rt for rt in vrf.rt_imports if not is_derivation_keyword(rt)
        ]
        rt_exports = [
            rt for rt in vrf.rt_exports if not is_derivation_keyword(rt)
        ]
        if len(rt_imports) != len(vrf.rt_imports) or len(
            rt_exports
        ) != len(vrf.rt_exports):
            out.append(
                " ! " + derived_review_comment(
                    "route-target",
                    "Cisco IOS-XE",
                    native_form="vnid <n> evpn-instance",
                    where=f"vrf definition {vrf.name}",
                )
            )
        if rt_imports or rt_exports or "ipv4" in families or "ipv6" not in families:
            out.append(" address-family ipv4")
            for rt in rt_imports:
                out.append(f"  route-target import {rt}")
            for rt in rt_exports:
                out.append(f"  route-target export {rt}")
            out.append(" exit-address-family")
        if "ipv6" in families:
            out.append(" address-family ipv6")
            out.append(" exit-address-family")
        out.append("!")

    if tag_every_native:
        out.append("vlan dot1q tag native")
        out.append("!")

    # --- VRRP version ---
    # IOS-XE has an IPv6 VRRP group in version 3 alone, and the version
    # is the device's: where one group needs it, or its source states
    # it, every VRRP group is written in its form
    # (:func:`_vrrp_v3_lines`).
    vrrp_v3 = _needs_vrrp_version_3(tree)
    if vrrp_v3:
        out.append("fhrp version vrrp v3")
        said = _version_3_said(tree)
        if said:
            out.append("! review: " + review(said))
        out.append("!")

    # --- track objects ---
    # A VRRP group of IOS-XE tracks an OBJECT, and the object an
    # interface's line protocol (Cisco, "Configuring Enhanced Object
    # Tracking"): each interface a group tracks is given one, before
    # the interfaces whose groups name it.
    track_objects = _track_objects(tree)
    for name, number in track_objects.items():
        out.append(f"track {number} interface {name} line-protocol")
    if track_objects:
        out.append("!")

    # --- interfaces ---
    # LAG members carry ``lag_member_of=<lag_name>``.  Cisco needs
    # the matching ``interface Port-channel<N>`` declared as a
    # peer top-level stanza, with the member's ``channel-group N
    # mode <mode>`` line inside the physical iface.  We emit
    # Port-channel stanzas FIRST (so they're declared before
    # member references) then the physical / SVI / Loopback /
    # Tunnel interfaces.
    lag_by_name: dict[str, CanonicalLAG] = {
        lag.name: lag for lag in tree.lags
    }
    # Sort: Port-channel first (so they bind before member refs),
    # then by canonical kind (physical, SVI, Loopback, Tunnel,
    # everything else).  Within each kind, sort by NATURAL port-
    # name order so output is operator-natural ("1/0/1" before
    # "1/0/2" before "1/0/10") regardless of the order parse /
    # synthesis populated tree.interfaces.  Without the natural
    # sort, set-iteration-driven synthesis from VLAN-centric
    # source codecs (Aruba "untagged 1/1-1/47" expansion) emitted
    # interfaces in random hash order — visually disorienting
    # for operators reading the rendered config.
    from ...canonical.transforms import _natural_port_sort_key

    def _iface_sort_key(iface: CanonicalInterface):
        n = iface.name.lower()
        if n.startswith("port-channel") or iface.name in lag_by_name:
            kind = 0
        elif n.startswith("vlan"):
            kind = 1
        elif n.startswith("loopback"):
            kind = 2
        elif n.startswith("tunnel"):
            kind = 3
        else:
            kind = 4
        return (kind, _natural_port_sort_key(iface.name))

    interfaces = [*routed.interfaces, *synth_svis]
    # ``vrf forwarding`` "removes all IPv4 and IPv6 addresses configured
    # on that interface" (Cisco, "MPLS VPN VRF CLI for IPv4 and IPv6
    # VPNs", read as a search excerpt), those of an earlier stanza too, so
    # it is in the first stanza of a name that is not a switched port's.
    two_vrfs = two_vrfs_by_name(interfaces)
    own = same_platform(tree.source_vendor, "cisco_iosxe_cli")
    ordered_ifaces = vrf_on_its_first_record(sorted(interfaces, key=_iface_sort_key))

    # Empty-stub elision (mirrors Junos commit `0fdf7e9`, finding #8
    # in tests/fixtures/real/user_smoke_findings.md).  Cross-vendor
    # source codecs preserve the source's port-name verbatim on the
    # canonical CanonicalInterface (OPNsense ``igc0`` / ``ixl0``,
    # MikroTik ``ether1``, etc.).  Without elision the IOS-XE render
    # leaks ``interface igc0`` literal stubs that have no body — pure
    # noise for an operator reading the rendered config and not even
    # accepted as a valid port name on the target device.  We emit
    # the bare ``interface NAME`` line ONLY when one of the following
    # holds:
    #
    #   (a) the canonical record carries any renderable body
    #       (description / IPs / MTU / shutdown / L2 / LAG / VRF),
    #   (b) the interface is referenced from a VLAN port-list
    #       (untagged / tagged) — Cisco needs the iface declared so
    #       the access/trunk binding has somewhere to live, OR
    #   (c) the interface name matches an IOS-XE physical-port shape
    #       (preserves round-trip for same-vendor renders that
    #       capture only Tier-3 grammar on a port).
    #
    # Names referenced from VLAN port lists.
    vlan_referenced_names: set[str] = set()
    for v in tree.vlans:
        for n in v.tagged_ports:
            vlan_referenced_names.add(n)
        for n in v.untagged_ports:
            vlan_referenced_names.add(n)

    # The VLAN interfaces of the Layer 2 VNIs, where an anycast gateway is.
    in_a_vni = {f"vlan{vx.vlan_id}" for vx in tree.vxlan_vnis}

    for iface in ordered_ifaces:
        body: list[str] = []
        if iface.description:
            body.append(f" description {iface.description}")
        body.extend(_anycast_gateway_lines(
            iface, tree.anycast_gateway_mac, iface.name.lower() in in_a_vni,
        ))
        # Ahead of the VRF and the address: a switched port takes
        # neither.
        body.extend(routed.lines(iface))
        body.extend(two_vrfs_lines(
            iface.name, two_vrfs.pop(iface.name.lower(), ()), "vrf forwarding", " ", clears=True,
        ))
        if iface.vrf:
            managed = "" if own else _MANAGEMENT_VRFS.says(iface)
            if managed:
                body.append(f" ! review: {managed}")
            body.append(f" vrf forwarding {iface.vrf}")
        # IPv4 addresses — Cisco needs dotted-decimal masks.  IOS-XE
        # only accepts ONE primary ``ip address`` per interface; every
        # subsequent address must be tagged ``secondary`` or the device
        # rejects the second line.  Per Cisco IP Addressing Services
        # Configuration Guide, IOS-XE 17.x, "Secondary IP Addressing"
        # — ``ip address ip-address mask [secondary [vrf vrf-name]]``.
        # Round-trips with the parse-side companion that drops the
        # ``secondary`` token before storing in the canonical list.
        # GAP 7: routed sub-interface 802.1Q tag.  Emitted before the IP
        # so the tag precedes the routed address (IOS-XE convention).
        # Capital Q matches Cisco's canonical style.  A Q-in-Q
        # sub-interface's inner tag is ``second-dot1q`` on the same line
        # (IOS-XE 17, "IEEE 802.1Q-in-Q VLAN Tag Termination").  The
        # sub-interface that takes the port's untagged frames says
        # ``native`` (``dot1q_native``; Cisco, "Configuring Layer 3
        # Subinterfaces").
        if iface.dot1q_vlan is not None:
            second = (
                f" second-dot1q {iface.dot1q_inner_vlan}"
                if iface.dot1q_inner_vlan is not None
                else " native" if iface.dot1q_native else ""
            )
            body.append(f" encapsulation dot1Q {iface.dot1q_vlan}{second}")
        for idx, addr in enumerate(iface.ipv4_addresses):
            mask = _prefix_to_mask(addr.prefix_length, vendor="cisco_iosxe_cli")
            suffix = " secondary" if idx > 0 else ""
            body.append(f" ip address {addr.ip} {mask}{suffix}")
        # An address that IS the anycast gateway is told by the
        # interface's ``mac-address`` above
        # (:func:`_anycast_gateway_lines`).  A gateway address beside
        # the interface's own (Junos, Arista VARP) has no form here.
        for addr in iface.ipv4_addresses:
            if (addr.virtual_gateway_address
                    and addr.virtual_gateway_address != addr.ip):
                # Cross-vendor anycast shape (Junos / Arista VARP) —
                # separate virtual IP.  No IOS-XE equivalent;
                # surface as a review comment so the operator can
                # decide whether to flip to VRRP or to mirror the
                # virtual IP onto the primary.  Emitted once per such
                # address.
                body.append(" ! review: " + review(
                    f"virtual_gateway_address="
                    f"{addr.virtual_gateway_address!r} differs from "
                    f"primary IP {addr.ip!r}; an IOS-XE anycast gateway "
                    f"is the interface's own address, the same on every "
                    f"switch",
                    f"interface {iface.name}",
                ))
        # GAP-EVPN-3: IPv6 addresses — IOS-XE uses CIDR natively
        # (no dotted-mask form for v6).  Link-local re-emits the
        # explicit keyword.
        for v6 in iface.ipv6_addresses:
            if v6.scope == "link-local":
                body.append(
                    f" ipv6 address {v6.ip}/{v6.prefix_length} link-local"
                )
            else:
                body.append(
                    f" ipv6 address {v6.ip}/{v6.prefix_length}"
                )
        # IPv6 dynamic-address mode.  IOS-XE supports the stateful
        # client (``dhcp``) and SLAAC (``autoconfig``).  Other
        # dhcp_client_v6 values that arrive from cross-vendor sources
        # (track6, 6rd, 6to4 — OPNsense-specific) drop to a review
        # comment because IOS-XE has no equivalent native form.
        if iface.dhcp_client_v6 == "dhcp6":
            body.append(" ipv6 address dhcp")
        elif iface.dhcp_client_v6 == "slaac":
            body.append(" ipv6 address autoconfig")
        elif iface.dhcp_client_v6:
            body.append(" ! review: " + review(
                f"dhcp_client_v6={iface.dhcp_client_v6} has no IOS-XE "
                f"equivalent",
                f"interface {iface.name}",
            ))
        # A tunnel's two ends, ahead of its mode, where IOS prints
        # them.  A source is an interface or an address; the tree
        # holds at most one of the two.
        tunnel_source = iface.tunnel_source_interface or iface.tunnel_source_address
        if tunnel_source:
            body.append(f" tunnel source {tunnel_source}")
        if iface.tunnel_destination:
            body.append(f" tunnel destination {iface.tunnel_destination}")
        # Tunnel-mode discriminator on Tunnel<N> stanzas.  The
        # canonical ``tunnel_type`` field disambiguates between GRE,
        # IPIP, IPSEC, and VXLAN encap.  A tunnel written with no mode
        # line is GRE on the device (Cisco: "The default is GRE
        # tunneling."), so one whose kind the tree does not hold -- a
        # mode its source parser does not read, or a source whose form
        # states none (OpenConfig has no tunnel mode) -- or holds as a
        # kind no line here writes is GRE on the device: a review line
        # says so.
        if iface.interface_type == "ianaift:tunnel":
            tt = iface.tunnel_type.lower()
            if tt == "gre":
                body.append(" tunnel mode gre ip")
            elif tt == "ipip":
                body.append(" tunnel mode ipip")
            elif tt == "ipsec":
                body.append(" tunnel mode ipsec ipv4")
            elif tt == "vxlan":
                body.append(" tunnel mode vxlan")
            elif tt == "eoip":
                # MikroTik-specific Ethernet-over-IP — no IOS-XE
                # equivalent; surface as a review comment.
                body.append(" ! review: " + review(
                    "tunnel_type=eoip has no IOS-XE equivalent "
                    "(MikroTik-only)",
                    f"interface {iface.name}",
                ))
            elif tt or is_a_numbered_tunnel(iface.name):
                body.append(" ! review: " + review(
                    tunnel_written_as_gre(tt, "IOS"),
                    f"interface {iface.name}",
                ))
        # Switchport — emit the mode FIRST (operator-natural
        # ordering), then EVERY captured switchport sub-attribute
        # regardless of mode.  Cisco IOS-XE tolerates declaring
        # ``switchport access vlan`` on a trunk port and
        # ``switchport trunk allowed vlan`` on an access port:
        # both are harmless on the inactive-mode side and become
        # active if the operator later flips the mode.  Real
        # captures from production switches sometimes carry both
        # (e.g. a port pre-configured for both possible modes
        # before deployment) — gating the render by mode would
        # silently drop the inactive-mode declarations and break
        # canonical-stable round-trip on those captures.
        # Every mode the tree holds is an IOS-XE mode, in the same
        # words (``dot1q-tunnel``, ``dynamic auto``).
        if iface.switchport_mode in switchport_modes("cisco_iosxe_cli"):
            body.append(f" switchport mode {iface.switchport_mode}")
        if iface.access_vlan is not None:
            body.append(
                f" switchport access vlan {iface.access_vlan}"
            )
        if iface.voice_vlan is not None:
            body.append(
                f" switchport voice vlan {iface.voice_vlan}"
            )
        # No native line for VLAN 1 on a TRUNK whose list holds it:
        # that is the platform's default, and no real capture prints
        # the line.  A native VLAN the list leaves out is written
        # whatever its id (stated, and not carried).  On a port in
        # another mode the line is written as it stands: the parser
        # puts no default for a port that does not say it is a
        # trunk, so a line left out there would not come back.
        native_vlan = iface.trunk_native_vlan
        if iface.switchport_mode == "trunk":
            native_vlan = switchport_trunk_native_value(
                "cisco_iosxe_cli", iface.trunk_allowed_vlans, native_vlan,
            )
        if native_vlan is not None:
            body.append(f" switchport trunk native vlan {native_vlan}")
        elif (
            iface.switchport_mode == "trunk" and not tag_every_native
            and iface.name not in stated and wants_no_untagged_vlan(
                "cisco_iosxe_cli", iface.trunk_allowed_vlans,
                iface.trunk_native_vlan,
            )
        ):
            body.append(" ! review: " + review(
                _NO_UNTAGGED_REVIEW, f"interface {iface.name}",
            ))
        if its_list_is_a_trunks(iface.switchport_mode):
            # On a trunk -- and on a port that negotiates one, which
            # carries the list once it is a trunk -- the list means
            # what it says.  No VLAN is ``none``.  Every VLAN is no line at all: it is the
            # default, it is what the device prints, and the ids
            # spelled out are one line of some 19,000 characters.
            # Any other list is written as ranges, as IOS prints it
            # (``1-99,101-4094``; two ids in a row stay ``10,11``): id
            # by id, as it was up to 0.8.2, a list of thousands of ids
            # was such a line too.
            vlan_list = switchport_trunk_allowed_value(
                "cisco_iosxe_cli", iface.trunk_allowed_vlans,
                coalesce=True,
            )
            if vlan_list is not None:
                body.append(f"{_ALLOWED_VLAN_LEAD}{vlan_list}")
        elif iface.trunk_allowed_vlans:
            # A list stated on a port that is not a trunk (see the
            # comment above the mode line): kept for the day the mode
            # is flipped.  Every id is the word for it there; any
            # other list is written as ranges, as on a trunk.
            if trunk_list_says(iface.trunk_allowed_vlans) == TRUNK_ALL:
                vlan_list = "all"
            else:
                vlan_list = _coalesce_vlan_ids(
                    sorted(set(iface.trunk_allowed_vlans)),
                )
            body.append(f"{_ALLOWED_VLAN_LEAD}{vlan_list}")
        if iface.mtu is not None:
            body.append(f" mtu {iface.mtu}")
        ip_mtu = ip_mtu_written("cisco_iosxe_cli", iface)
        if ip_mtu is not None:
            body.append(f" ip mtu {ip_mtu}")
        if iface.ipv6_mtu is not None:
            body.append(f" ipv6 mtu {iface.ipv6_mtu}")
        # LAG-membership marker.  Mode normalisation: canonical
        # ``active`` → LACP active; ``passive`` → LACP passive;
        # ``static`` → mode ``on`` (no LACP).
        if iface.lag_member_of:
            lag = lag_by_name.get(iface.lag_member_of)
            lag_num = _extract_lag_number(iface.lag_member_of)
            mode = (lag.mode if lag else "active") or "active"
            wire_mode = {
                "active": "active",
                "passive": "passive",
                "static": "on",
                "on": "on",
                # No active-backup bond here: a static aggregate, said
                # in a review line (netcanon.migration._bonds).
                ACTIVE_BACKUP: "on",
            }.get(mode.lower(), "active")
            if lag_num is not None:
                body.append(
                    f" channel-group {lag_num} mode {wire_mode}"
                )
                if mode == ACTIVE_BACKUP:
                    body.append(
                        f" ! {active_backup_review(f'Port-channel{lag_num}')}"
                    )
        # Enabled state — Cisco default is ``no shutdown`` so
        # we only emit when explicitly disabled.  Parsers that
        # didn't see ``shutdown`` leave enabled=True.
        if not iface.enabled:
            body.append(" shutdown")
        # Beside a static address the client is said, not written: no
        # page found says that IOS keeps both, unless an IOS-XE config
        # stated them.  Up to 0.8.2 both were written, in a job that
        # said nothing.
        if iface.dhcp_client:
            if iface.ipv4_addresses and not same_platform(
                tree.source_vendor, "cisco_iosxe_cli",
            ):
                body.append(" ! review: " + review(
                    client_beside_an_address("ip address dhcp"),
                    f"interface {iface.name}",
                ))
            else:
                body.append(" ip address dhcp")

        # VRRP groups.  The classic form, a line an attribute, is
        # written (IOS-XE 15.x onward) unless a group of the config has
        # an IPv6 virtual address, which only the blocks of version 3
        # state (:func:`_vrrp_v3_lines`).  An HSRP group is written as
        # ``standby`` lines
        # (:func:`_standby_lines`), after ``standby version 2`` where a
        # group holds or needs it.  A mode that has no IOS-XE equivalent
        # (``carp``) surfaces as a review comment.
        if any(_needs_hsrp_version_2(g) for g in iface.vrrp_groups):
            body.append(" standby version 2")
        subnets6: dict[int, set[int]] | None = None
        for group in iface.vrrp_groups:
            gid = group.group_id
            if group.mode == "hsrp":
                body.extend(_standby_lines(group, f"interface {iface.name}"))
                continue
            if group.mode and group.mode != "vrrp":
                body.append(" ! review: " + review(
                    f"vrrp_groups[{gid}].mode={group.mode!r} has no IOS-XE "
                    f"equivalent",
                    f"interface {iface.name}",
                ))
                continue
            if _a_key_version_3_cannot_hold(group):
                body.append(" ! review: " + review(
                    f"vrrp {gid} is not written: its source runs VRRP "
                    f"version 3{_by_default(tree)} and has a key, and "
                    "version 3 carries no "
                    "authentication (RFC 5798), so the key had no effect on "
                    "the wire; the classic form, which takes a key, is "
                    "version 2, which the other routers of the group do not "
                    "run; write the group by hand without the key if that "
                    "is meant",
                    f"interface {iface.name}",
                ))
                continue
            if vrrp_v3:
                if subnets6 is None:
                    subnets6 = _ipv6_subnets(iface)
                body.extend(_vrrp_v3_lines(group, iface, subnets6, track_objects))
                continue
            if group.virtual_ipv6s:
                # No group has a link-local virtual address, which an
                # IPv6 group of IOS-XE cannot do without.
                body.extend(_vrrp_ipv6_addresses(group, iface, {})[1])
                if not group.virtual_ips:
                    continue
            # Primary virtual IP — first element is the canonical
            # primary; secondaries get the ``secondary`` trailer.
            for idx, vip in enumerate(group.virtual_ips):
                if idx == 0:
                    body.append(f" vrrp {gid} ip {vip}")
                else:
                    body.append(f" vrrp {gid} ip {vip} secondary")
            if group.priority != 100:
                body.append(f" vrrp {gid} priority {group.priority}")
            # Preemption is written either way, the default included:
            # Cisco's VRRP guide says "By default, a preemptive scheme
            # is enabled" and gives ``vrrp group preempt [delay minimum
            # seconds]``, so the line is valid at the default, and it
            # puts the setting in the output where a reader sees it.
            # The device's own printout leaves it out at the default
            # (the BR1 capture has no preempt line), so a round trip of
            # a capture gains it.  Pinned by
            # ``test_preempt_default_round_trips``.
            if group.preempt:
                body.append(f" vrrp {gid} preempt")
            else:
                body.append(f" no vrrp {gid} preempt")
            if group.description:
                body.append(
                    f" vrrp {gid} description {group.description}"
                )
            scheme, key = typed_key(group.authentication) or ("", "")
            if splits(key):
                # The key is one word (`text`: "up to eight alphanumeric
                # characters"); the group is kept without it.
                body.append(
                    " ! " + left_out(
                        f"vrrp {gid} authentication", "Cisco IOS-XE",
                    )
                )
            elif scheme == "md5":
                body.append(f" vrrp {gid} authentication md5 key-string {key}")
            elif scheme == "plain":
                body.append(f" vrrp {gid} authentication text {key}")
            elif group.authentication:
                # The value is a secret: the line says where, never what.
                body.append(
                    f" ! vrrp {gid} authentication -- review: " + review(
                        why_not_written(group.authentication, "IOS-XE"),
                        f"interface {iface.name}, vrrp {gid} authentication",
                    )
                )
            for tracked in group.track_interfaces:
                number = track_objects.get(tracked)
                cost = group.track_decrements.get(tracked)
                if number is not None:
                    # Cisco's range for a decrement, 1 through 255, is
                    # the tree's.
                    body.append(
                        f" vrrp {gid} track {number}"
                        + ("" if cost is None else f" decrement {cost}")
                    )
                else:
                    body.append(" ! review: " + review(
                        _no_track_object(gid, tracked),
                        f"interface {iface.name}",
                    ))
            # ``timers advertise N`` — only emit when the canonical
            # value differs from the IOS-XE default of 1 second.
            if group.advertisement_interval not in (0, 1):
                body.append(
                    f" vrrp {gid} timers advertise "
                    f"{group.advertisement_interval}"
                )

        # Elision predicate.
        is_native_port = bool(_IS_CISCO_PHYSICAL_PORT_RE.match(iface.name))
        is_vlan_referenced = iface.name in vlan_referenced_names
        if not body and not is_native_port and not is_vlan_referenced:
            # Foreign port name with no body and no incoming reference —
            # skip entirely.  Suppresses ``interface igc0`` /
            # ``interface ether1`` etc. from cross-vendor renders.
            continue
        if not body and is_vlan_referenced and not is_native_port:
            # Foreign port referenced from a VLAN port list — keep the
            # bare ``interface NAME`` line so the membership has a
            # binding target, but flag for operator review.
            out.append(f"interface {iface.name}")
            out.append("! " + review_line(
                f"interface {iface.name}",
                "foreign port name preserved from source vendor; rename "
                "to a native IOS-XE port before deploy",
            ))
            out.append("!")
            continue
        out.append(f"interface {iface.name}")
        out.extend(body)
        out.append("!")

    # --- VLANs ---
    # Cisco form: ``vlan N`` + ``  name X``.  Port membership is
    # carried on the per-interface ``switchport access vlan`` /
    # ``trunk allowed vlan`` lines above; this block is just the
    # VLAN-database declaration.
    out.extend(
        f"! {said}" for said in _SERVICE.left_in(tree.vlans, tree.source_vendor)
    )
    # One name, one VLAN: a second VLAN of a name is written without it.
    written_with_no_name, names_said = names_left_out(tree.vlans)
    out.extend(names_said)
    for vlan in tree.vlans:
        out.append(f"vlan {vlan.id}")
        if vlan.name and vlan.id not in written_with_no_name:
            out.append(f" name {vlan.name}")
        out.extend(f" {line}" for line in _SERVICE.lines(vlan, tree.source_vendor))
    if tree.vlans:
        out.append("!")

    # --- VXLAN / EVPN overlay (promotion #16) ---
    # L2 VLAN↔VNI bindings render as ``vlan configuration <vlan_id> /
    # member evpn-instance 1 vni <vni>`` (the ``evpn-instance`` number is
    # not carried canonically — 1 matches the single ``l2vpn evpn instance
    # 1`` most IOS-XE EVPN leaves declare, and re-parse maps it back to the
    # same vlan_id).  The VTEP source-interface, per-VNI multicast group,
    # and L3VNI→VRF bindings render under ``interface nve1`` — the same
    # stanza the parser intercepts.  Mirrors the cisco_nxos VTEP emitter.
    l3vnis = sorted(
        (ri.l3_vni, ri.name)
        for ri in tree.routing_instances
        if ri.l3_vni is not None and ri.name
    )
    # A VLAN's VNI that is a VRF's L3 VNI is that alone: the VLAN is the
    # L3 VNI's own, which Cisco binds with ``member vni <vni>`` and no
    # EVPN instance, and its ``nve1`` line names the VRF.
    routed_vnis = {vni for vni, _name in l3vnis}
    ordered_vx = sorted(tree.vxlan_vnis, key=lambda x: x.vni)
    if ordered_vx or l3vnis:
        for vx in ordered_vx:
            why = vni_vlan_not_stated(vx)
            if why:
                out.append(f"! review: {why}")
            out.append(f"vlan configuration {vx.vlan_id}")
            out.append(
                f" member vni {vx.vni}" if vx.vni in routed_vnis
                else f" member evpn-instance 1 vni {vx.vni}"
            )
        if ordered_vx:
            out.append("!")
        # A source no record states is not invented: a review line
        # stands where it would go.
        source_iface = next(
            (x.source_interface for x in ordered_vx if x.source_interface), "",
        )
        out.append("interface nve1")
        out.append(" no ip address")
        if source_iface:
            out.append(f" source-interface {source_iface}")
        else:
            out.append(no_vtep_source(
                " ", "source-interface", vtep_source_address_of(ordered_vx),
            ))
        out.append(" host-reachability protocol bgp")
        for vx in ordered_vx:
            if vx.vni in routed_vnis:
                why = replication_of_an_l3_vni(vx)
                if why:
                    out.append(f" ! review: {why}")
            elif vx.mcast_group:
                out.append(f" member vni {vx.vni} mcast-group {vx.mcast_group}")
            elif vx._replication_unknown:
                # The line needs one of the two: neither is made up.
                out.append(f" ! review: {replication_not_known(vx)}")
            else:
                # Cisco's syntax has one of the two ways to replicate a
                # VNI's broadcast on the line (``member vni <n>
                # {ingress-replication | mcast-group <group>}``); a
                # record with no group is head-end replication.
                out.append(f" member vni {vx.vni} ingress-replication")
        for l3vni, vrf_name in l3vnis:
            out.append(f" member vni {l3vni} vrf {vrf_name}")
        out.append("!")

    # --- static routes ---
    for route in tree.static_routes:
        tail = ""
        if route.metric and route.metric > 0:
            tail = f" {route.metric}"
        target = route.gateway or route.interface
        if not target:
            continue
        # Two-token next-hop ``<iface> <gateway>`` (directly-attached egress
        # with an explicit forwarding address): emit BOTH, interface first, to
        # match the ``ip route <dest> <mask> <iface> <gateway>`` grammar.
        # Without this a route carrying both fields drops the interface — the
        # render half of the two-token round-trip (HEAD-review L1-8).
        if route.interface and route.gateway:
            target = f"{route.interface} {route.gateway}"
        # ``name <NAME>`` route label (run3): IOS-XE route names are a
        # single whitespace-free token.  A multi-word description (e.g. a
        # Junos free-text route description) reaches this line already
        # written as one word, with a review line (``one_value_tree``
        # above; the matrix declares /routing/static-route/description
        # lossy for that case).  Single-token names round-trip losslessly.
        name_tail = ""
        if route.description:
            name_tail = f" name {route.description}"
        # Per-VRF routes carry the ``vrf <NAME>`` qualifier between the
        # ``ip route`` keyword and the destination (v0.2.0 — graduated
        # /routing/static-route/vrf from unsupported to supported).
        vrf_prefix = f"vrf {route.vrf} " if route.vrf else ""
        # IPv6 destinations use the ``ipv6 route`` keyword with the prefix
        # form (no dotted mask) — forcing them through the IPv4
        # ``ip route <dest> <mask>`` path raised RenderError on the >32
        # prefix length.  IOS-XE: ``ipv6 route [vrf X] <prefix>/<len> <nh>``.
        if ":" in (route.destination or ""):
            out.append(
                f"ipv6 route {vrf_prefix}{route.destination} "
                f"{target}{tail}{name_tail}",
            )
            continue
        dest, mask = _cidr_to_dest_mask(route.destination)
        out.append(f"ip route {vrf_prefix}{dest} {mask} {target}{tail}{name_tail}")
    if tree.static_routes:
        out.append("!")

    # --- DHCP server pools ---
    # A pool's range is written as the exclusions on either side of it,
    # and where it is served is checked against the interfaces this
    # output holds (:mod:`.dhcp_pools`, which cites Cisco's guide).
    out.extend(render_pools(
        tree.dhcp_servers, [*tree.interfaces, *synth_svis], _cidr_to_dest_mask,
    )[0])

    # --- RADIUS servers ---
    for server in tree.radius_servers:
        out.append(f"radius server {server.host}")
        out.append(f" address ipv4 {server.host} auth-port "
                   f"{server.auth_port} acct-port {server.acct_port}")
        # (#482) See netcanon/migration/_radius_secrets.py — a secret
        # encrypted under the SOURCE device's key cannot be re-used
        # here, and IOS-XE reads this slot as the literal secret.
        if server.key:
            if not radius_secret_is_migratable(
                server.key, tree.source_vendor, "cisco_iosxe_cli",
            ):
                out.append(
                    format_radius_review_comment(
                        server.host,
                        comment_syntax="exclamation",
                        target_label="Cisco IOS-XE",
                        secret=server.key,
                    )
                )
            elif not server.key.startswith(IOSXE_ENVELOPE) and (
                not_kept_to_the_end_of_a_line(unwrap_native_secret(server.key))
            ):
                # The key runs to the end of its line (Cisco: spaces
                # inside it and a quote are part of it).  A leading space
                # IOS-XE drops, a trailing one goes with the end of a
                # line of a file, and no page speaks of other white space.
                out.append("! " + left_out(
                    f"the key of RADIUS server {server.host}",
                    "Cisco IOS-XE",
                    reason=(
                        "a value of it begins or ends with white space, or "
                        "holds white space other than the space, and a key "
                        "that runs to the end of its line on Cisco IOS-XE "
                        "is not established to keep such a value whole"
                    ),
                ))
            else:
                out.append(f" key {_radius_key_text(server.key)}")
        out.append("!")

    # --- SNMP block ---
    if tree.snmp is not None:
        s = tree.snmp
        # A community is one word ("Blank spaces are not permitted"):
        # one that holds white space is left out, with every trap host
        # that would carry it -- a second word would be read as the
        # next argument (an ACL), not refused.  Each community is
        # written with its access, ``RO`` or ``RW``.
        for c in s.communities:
            if splits(c.community):
                out.append(
                    "! " + left_out("an SNMP community", "Cisco IOS-XE"),
                )
            else:
                access = "RW" if c.read_write else "RO"
                out.append(f"snmp-server community {c.community} {access}")
        if s.location:
            out.append(f"snmp-server location {s.location}")
        if s.contact:
            out.append(f"snmp-server contact {s.contact}")
        # IOS-XE requires the community (or v3 user) as the trailing
        # argument; a bare `snmp-server host <ip>` is rejected AND
        # silently discarded the community.  Authentic corpus form:
        # `snmp-server host 10.1.2.3 version 2c dummycommunity`.  Each
        # host is sent its own community.  Where the tree holds none for
        # it the host is a review line: none is invented
        # (`no_trap_community`).  And IOS inserts a host line's community
        # that is no `snmp-server community` as a read community of its
        # own (Cisco, `snmp-server host`), open to every host: a host
        # whose community is none of the tree's is a review line too.
        # A later host line for one address overwrites the earlier
        # (Cisco, `snmp-server host`, Usage Guidelines), so an address
        # is written as its first host, and a host of it sent another
        # community, or as another v3 user, is a review line
        # (`second_host_line_said`).  A host sent SNMPv3 notifications
        # names its user (`version 3 {noauth | auth | priv} <user>`),
        # and is written only beside that user: the hosts go here, and
        # are made after the users (`_trap_host_lines`).
        hosts_at = len(out)
        users_written: set[str] = set()
        # Each user written, for the groups declared before them, and
        # what is declared, for each user to be checked against.
        written: list = []
        declared = v3_groups_declared(s.v3_users, default="v3group")
        # SNMPv3 USM users.  Cisco syntax pairs auth/priv with the v3
        # keyword; each protocol is written as the syntax line names it
        # (``sha-2 256``, ``aes 128``), from :data:`_SNMPV3_AUTH` and
        # :data:`_SNMPV3_PRIV`, and a user of one IOS-XE has not is a
        # review line in place of the user.
        for u in s.v3_users:
            # ⚠️ This slot takes the operator's PASSPHRASE -- IOS-XE derives
            # the localised USM key from it.  A value that is ALREADY a key
            # (NX-OS `localizedkey`, Junos `authentication-key`, VyOS
            # `encrypted-password`, AOS-CX ciphertext, FortiGate `ENC`) run
            # through that derivation a second time yields a user that commits
            # cleanly and authenticates nobody.  Refuse it; a passphrase source
            # was already correct and is untouched.
            # Policy: :mod:`netcanon.migration._usm_keys`.
            if refuses_snmpv3_user(u, tree.source_vendor):
                kind = user_usm_kind(u, tree.source_vendor)
                out.append(
                    f"! snmpv3 user {u.name} -- review: a {kind} USM key "
                    f"belongs to the source agent, so IOS-XE cannot re-derive "
                    f"it; re-create this user and re-key it on the target"
                )
                continue
            # Name, group and both passphrases are one word each on this
            # line; a second word is read as the next argument.
            if any(
                splits(v) for v in (
                    u.name, u.group, u.auth_passphrase, u.priv_passphrase,
                )
            ):
                out.append(
                    "! " + left_out(f"snmpv3 user {u.name}", "Cisco IOS-XE")
                )
                continue
            # A privacy key that names no cipher is said in place of
            # the user: written with another cipher, or with none, it
            # is not the user the source holds.
            said = unstated_cipher(u, tree.source_vendor, "cisco_iosxe_cli")
            if said:
                out.append("! " + said)
                continue
            lacked = snmpv3_protocols_lacked(u)
            if lacked:
                out.append("! " + review_line(
                    f"snmpv3 user {u.name}",
                    f"Cisco IOS-XE has no {' and no '.join(lacked)}, and a "
                    f"user written with another would not match its "
                    f"manager; re-create this user on the target",
                ))
                continue
            # AES-192 / AES-256 with a hash too short for the key: IOS-XE
            # extends the key with Cisco's method, and a source that
            # extends it otherwise is another user here.
            fit = aes_key_fit(u, tree.source_vendor, "cisco_iosxe_cli", "Cisco IOS-XE")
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
                u, group, "Cisco IOS-XE", declared=declared,
            )
            if undeclared:
                out.append("! " + undeclared)
            line = [
                f"snmp-server user {u.name} {group} v3",
            ]
            # Recovering an already-derived key is only half the job: the bare
            # slot takes a PASSPHRASE and IOS-XE derives from it, so a stored
            # key must go back out behind its own ``encrypted`` keyword or the
            # device derives a key from a key (same-vendor re-render).
            if classify_usm_key(
                u.auth_passphrase, tree.source_vendor, u.auth_kind,
            ) != PLAINTEXT:
                line.append("encrypted")
            if u.auth_protocol:
                auth = _SNMPV3_AUTH[u.auth_protocol.lower()]
                line.append(f"auth {auth} {u.auth_passphrase}")
            if u.priv_protocol:
                priv = _SNMPV3_PRIV[fit.protocol]
                line.append(f"priv {priv} {u.priv_passphrase}")
            out.append(" ".join(line))
            users_written.add(u.name)
            written.append(u)
        out[hosts_at:hosts_at] = [
            *v3_group_lines(written, "v3", beside=s.v3_users, default="v3group"),
            *_trap_host_lines(s, users_written),
        ]
        if (s.communities or s.location or s.contact
                or s.trap_hosts or s.v3_users):
            out.append("!")

    # --- raw_sections passthrough ---
    # Tier-3 raw blocks the source carried through.  Emit as-is
    # under ``! raw_section: <name>`` markers so the operator can
    # see what didn't auto-translate.  Skipped if empty.
    for name, body in tree.raw_sections.items():
        out.append(f"! raw_section: {name}")
        for ln in ticked(body.splitlines()):
            out.append(ln)
        out.append("!")

    out.append("end")
    return "\n".join(out) + "\n"


# Cisco IOS-XE physical-port name shapes.  Used by the empty-stub
# elision predicate (mirrors the Junos pattern in
# ``juniper_junos/render.py::_IS_JUNOS_PHYSICAL_PORT_RE``) to decide
# whether a content-free canonical iface is "really there" (same-
# vendor source where the parser captured only Tier-3 grammar) or a
# foreign port name leaking through from a cross-vendor source
# (OPNsense ``igc0``, MikroTik ``ether1``, etc.) that should be
# elided from the rendered config.  Covers the IOS-XE families an
# operator would expect to see on real hardware (including the
# wide-and-weird Batfish-corpus families like ``Crypto-Engine``,
# ``Wideband-Cable``, ``Wlan-GigabitEthernet``, ``Dot11Radio``).
# Match is case-insensitive because real IOS-XE accepts both
# ``Vlan100`` and ``vlan100`` (parse-side treats them identically).
_CISCO_PORT_PREFIX_ALTS = "|".join((
    # Ethernet families.
    r"FastEthernet",
    r"GigabitEthernet",
    r"TenGigabitEthernet",
    r"TwentyFiveGigE",
    r"FortyGigabitEthernet",
    r"HundredGigE",
    r"AppGigabitEthernet",
    r"Ethernet",
    # Aggregate / virtual.
    r"Port-channel",
    r"Loopback",
    r"Vlan",
    r"Tunnel-ip6",
    r"Tunnel-ip",
    r"Tunnel",
    r"Management",
    r"BDI",
    r"Serial",
    r"Async",
    r"Null",
    r"VirtualPortGroup",
    r"Multilink",
    r"Dialer",
    r"Group-Async",
    r"BVI",
    r"pseudowire",
    r"nve",
    r"GMPLS",
    r"Voice",
    # Wireless / Cable / WiFi families.
    r"Dot11Radio",
    r"Wlan-GigabitEthernet",
    r"Wlan-ap",
    r"Wideband-Cable",
    r"Modular-Cable",
    r"Cable",
    r"Crypto-Engine",
))
_IS_CISCO_PHYSICAL_PORT_RE = re.compile(
    rf"^(?:{_CISCO_PORT_PREFIX_ALTS})[\s\d/.:]*$",
    re.IGNORECASE,
)


def _trap_host_lines(snmp: Any, users_written: set[str]) -> list[str]:
    """The ``snmp-server host`` lines of *snmp*'s trap hosts, one for
    each address and kind of notification (:data:`ONE_HOST_LINE_IOS`):
    a host sent informs is written ``informs`` ("If no keyword is
    specified, traps are sent").

    Args:
        snmp: The tree's SNMP block.
        users_written: The v3 users the output writes, by name: a host
            sent SNMPv3 notifications as another is a comment line
            (:func:`v3_trap_user_not_written`).
    """
    lines: list[str] = []
    written: dict[tuple[str, str], str] = {}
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
                lines.append("! " + left_out(where, "Cisco IOS-XE"))
                continue
            if not community:
                lines.append(no_trap_community("!", where))
                continue
            if not snmp.is_a_read_community(community):
                lines.append(trap_only_community("!", where, TRAP_ONLY_IOS))
                continue
            sent = f"version 2c {community}"
        key = (host.address, host.notification)
        if written.setdefault(key, sent) != sent:
            lines.append("! " + second_host_line_said(where, ONE_HOST_LINE_IOS))
            continue
        lines.append(f"{where} {sent}")
    return lines


def _needs_hsrp_version_2(group: Any) -> bool:
    """Whether *group* is an HSRP group to be written for version 2:
    one whose interface states it (``hsrp_version``), or one that
    version 1 cannot hold.

    "The group number range is from 0 to 255 for HSRP version 1 and
    from 0 to 4095 for HSRP version 2", and "HSRP version 2 must be
    enabled on an interface before HSRP IPv6 can be configured"
    (Cisco's HSRP guides).
    """
    return group.mode == "hsrp" and (
        group.hsrp_version == 2
        or group.group_id > V1_GROUP_MAX or bool(group.virtual_ipv6s)
    )


#: The highest number of a track object (Cisco, "Configuring Enhanced
#: Object Tracking": an object number from 1 to 1000).
_TRACK_OBJECTS_MAX = 1000


def _track_objects(tree: CanonicalIntent) -> dict[str, int]:
    """The track object each interface a VRRP group tracks is given,
    numbered from 1 in the order the groups name them.

    An HSRP group is not asked (:func:`_standby_lines` writes no track
    line), nor a group of a mode IOS-XE has no form for.  A name that
    is not one word, which an ``interface`` word of a track line cannot
    take, is given no object, nor a name past
    :data:`_TRACK_OBJECTS_MAX`; the group's line for it is a review
    line.

    Returns:
        Interface name to object number.
    """
    numbers: dict[str, int] = {}
    for iface in ticked(tree.interfaces):
        for group in iface.vrrp_groups:
            if group.mode not in ("", "vrrp"):
                continue
            for name in group.track_interfaces:
                if name in numbers or len(name.split()) != 1:
                    continue
                if len(numbers) < _TRACK_OBJECTS_MAX:
                    numbers[name] = len(numbers) + 1
    return numbers


#: The longest advertisement interval of VRRP version 3, in whole
#: seconds: its field holds 4,095 hundredths of a second (RFC 5798,
#: section 5.2.7).
_VRRP_V3_INTERVAL_MAX = 40


def _needs_vrrp_version_3(tree: CanonicalIntent) -> bool:
    """Whether every VRRP group of the output is version 3: a group of
    *tree* states version 3 (``vrrp_version``), or has an IPv6 virtual
    address IOS-XE can be told (:func:`_an_ipv6_group_needs_version_3`).

    The version is the whole device's (``fhrp version vrrp v3``): "When
    VRRPv3 is in use, VRRPv2 is unavailable" (Cisco, "VRRPv3 Protocol
    Support").  Up to 0.8.2 a group of version 3 with no IPv6 address
    was written in the classic form, which is version 2.
    """
    return _an_ipv6_group_needs_version_3(tree) or any(
        group.mode in ("", "vrrp") and group.vrrp_version == 3
        and not _a_key_version_3_cannot_hold(group)
        for iface in ticked(tree.interfaces) for group in iface.vrrp_groups
    )


def _a_key_version_3_cannot_hold(group: Any) -> bool:
    """Whether *group* is a VRRP group whose source runs version 3
    and has a key, which is not written.

    Version 3 carries no authentication (RFC 5798), so the key had no
    effect on the wire, and the classic form, which takes a key, is
    version 2, which its other routers do not run.  Whether the group
    is meant to run without the key is the operator's to say: the line
    says what is known, and the group is not written without it.  A
    group that states no version keeps the form it had up to 0.8.2.
    """
    return (
        group.mode in ("", "vrrp") and group.vrrp_version == 3
        and bool(group.authentication)
    )


def _by_default(tree: CanonicalIntent) -> str:
    """`` (RouterOS 7's default)`` for a tree of RouterOS 7, whose
    groups run version 3 where they state none
    (``VRRP_VERSION_NOT_STATED``); ``""`` for any other."""
    if (
        tree.source_vendor == "mikrotik_routeros"
        and tree.source_version.startswith("7.")
    ):
        return " (RouterOS 7's default)"
    return ""


def _an_ipv6_group_needs_version_3(tree: CanonicalIntent) -> bool:
    """Whether a VRRP group of *tree* has an IPv6 virtual address IOS-XE
    can be told, which version 3 alone has.

    Cisco has IPv6 VRRP in version 3 alone: a ``vrrp <group>
    address-family ipv6`` block, under the global ``fhrp version vrrp
    v3``, which is the version of the whole device ("VRRPv3 Protocol
    Support", IOS XE 17.x).  Such a group "requires a primary virtual
    link-local IPv6 address to allow the group to operate", so one
    whose source states none is not written, and asks for nothing.
    """
    return any(
        group.mode in ("", "vrrp")
        and any(_is_link_local_v6(vip) for vip in group.virtual_ipv6s)
        for iface in ticked(tree.interfaces) for group in iface.vrrp_groups
    )


def _version_3_said(tree: CanonicalIntent) -> str:
    """The review line above an output of VRRP version 3, ``""`` where
    there is nothing to say: every IPv4 group is stated version 3, or
    each that is not states no version and comes from IOS-XE itself,
    whose groups of the two forms are never on one device.

    A group whose source states version 2 is named: the other routers
    of it run version 2, and do not peer with a router of version 3.
    """
    not_three = [
        (iface.name, group)
        for iface in ticked(tree.interfaces) for group in iface.vrrp_groups
        if group.mode in ("", "vrrp") and group.virtual_ips
        and group.vrrp_version != 3
    ]
    stated_two = [
        f"{name} vrrp {group.group_id}"
        for name, group in not_three if group.vrrp_version == 2
    ]
    if not not_three or (
        not stated_two and same_platform(tree.source_vendor, "cisco_iosxe_cli")
    ):
        return ""
    lead = (
        "IOS-XE takes an IPv6 virtual address in version 3 alone and"
        if _an_ipv6_group_needs_version_3(tree)
        else "the source states version 3 for a group, and IOS-XE"
    )
    said = (
        f"every VRRP group here is version 3: {lead} has one version for "
        "the whole device, so the other routers of each IPv4 group have "
        "to run version 3 too"
    )
    if stated_two:
        said += f"; the source states version 2 for {a_few_named(stated_two)}"
    return said


def _ipv6_int(text: str) -> int | None:
    """The address *text* as an integer; ``None`` where it is not an IPv6
    address."""
    try:
        return int(ipaddress.IPv6Address(text))
    except ValueError:
        return None


def _ipv6_subnets(iface: CanonicalInterface) -> dict[int, set[int]]:
    """The subnets of the IPv6 addresses of *iface*: each prefix length,
    with the first bits of the addresses that have it."""
    subnets: dict[int, set[int]] = {}
    for address in iface.ipv6_addresses:
        value = _ipv6_int(address.ip)
        if value is not None and 0 <= address.prefix_length <= 128:
            subnets.setdefault(address.prefix_length, set()).add(
                value >> (128 - address.prefix_length),
            )
    return subnets


def _vrrp_ipv6_addresses(
    group: Any, iface: CanonicalInterface, subnets: dict[int, set[int]],
) -> tuple[list[str], list[str]]:
    """The IPv6 virtual addresses of a VRRP *group* as version 3 states
    them, and what is said of the others.

    The link-local one is ``address <ip> primary``, and any other
    follows it with the prefix length of the subnet of *iface* it is in
    (``address 2001:DB8:20::1/64``), as Cisco's examples have them.  An
    address is left out and said where the group has no link-local one,
    where it is a second link-local one, and where no address of the
    interface has a subnet that holds it.

    Args:
        group: The canonical VRRP group.
        iface: The interface it is on.
        subnets: The interface's IPv6 subnets (:func:`_ipv6_subnets`).

    Returns:
        The ``address`` lines, and the review lines.
    """
    lines: list[str] = []
    second: list[str] = []
    outside: list[str] = []
    primary = next((v for v in group.virtual_ipv6s if _is_link_local_v6(v)), None)
    if primary is not None:
        lines.append(f"  address {primary} primary")
    for vip in group.virtual_ipv6s:
        if primary is None or vip == primary:
            continue
        if _is_link_local_v6(vip):
            second.append(vip)
            continue
        value = _ipv6_int(vip)
        length = None if value is None else next(
            (n for n in sorted(subnets, reverse=True) if value >> (128 - n) in subnets[n]),
            None,
        )
        if length is None:
            outside.append(vip)
        else:
            lines.append(f"  address {vip}/{length}")
    return lines, [
        " ! review: " + review(
            f"vrrp {group.group_id}: the IPv6 virtual address "
            f"{a_few_named(left)} is not written: {why}",
            f"interface {iface.name}",
        )
        for left, why in (
            (
                group.virtual_ipv6s if primary is None else [],
                "an IPv6 group of IOS-XE needs a link-local virtual address, "
                "and the source states none",
            ),
            (second, "a group has one link-local virtual address"),
            (
                outside,
                "IOS-XE takes it with a prefix length, and no IPv6 address of "
                "the interface is in its subnet",
            ),
        ) if left
    ]


def _vrrp_v3_lines(
    group: Any,
    iface: CanonicalInterface,
    subnets: dict[int, set[int]],
    track_objects: dict[str, int],
) -> list[str]:
    """A VRRP group in the form of version 3: ``vrrp <group>
    address-family {ipv4|ipv6}``, the group's statements indented under
    it, ``exit-vrrp`` (Cisco, "VRRPv3 Protocol Support").

    A group of both families is two blocks with the same statements.
    ``timers advertise`` is in milliseconds here, and preemption is the
    default, so only ``no preempt`` is written.

    What is not written is said in a review line: a virtual address
    (:func:`_vrrp_ipv6_addresses`), a key (version 3 has no
    authentication, RFC 5798), an interval past
    :data:`_VRRP_V3_INTERVAL_MAX`, a tracked interface that was given no
    object, and a group with no address at all.

    Args:
        group: The canonical VRRP group.
        iface: The interface it is on.
        subnets: The interface's IPv6 subnets (:func:`_ipv6_subnets`).
        track_objects: The object of each tracked interface
            (:func:`_track_objects`).

    Returns:
        The group's lines, each with its leading space.
    """
    gid = group.group_id
    where = f"interface {iface.name}"
    six, said = _vrrp_ipv6_addresses(group, iface, subnets)
    families = [
        (family, addresses) for family, addresses in (
            ("ipv4", [
                f"  address {vip} " + ("secondary" if idx else "primary")
                for idx, vip in enumerate(group.virtual_ips)
            ]),
            ("ipv6", six),
        ) if addresses
    ]
    if not families:
        return said or [" ! review: " + review(
            f"vrrp {gid} has no virtual address, so it is not written", where,
        )]
    block: list[str] = []
    if group.priority != 100:
        block.append(f"  priority {group.priority}")
    if not group.preempt:
        block.append("  no preempt")
    if group.description:
        block.append(f"  description {group.description}")
    if group.advertisement_interval > _VRRP_V3_INTERVAL_MAX:
        said.append(" ! review: " + review(
            f"vrrp {gid}: an interval of {group.advertisement_interval} seconds "
            f"is past the {_VRRP_V3_INTERVAL_MAX} version 3 of VRRP can state; "
            f"not written, so the group advertises every second",
            where,
        ))
    elif group.advertisement_interval not in (0, 1):
        block.append(f"  timers advertise {group.advertisement_interval * 1000}")
    for tracked in group.track_interfaces:
        number = track_objects.get(tracked)
        cost = group.track_decrements.get(tracked)
        if number is not None:
            block.append(
                f"  track {number}" + ("" if cost is None else f" decrement {cost}")
            )
        else:
            said.append(" ! review: " + review(
                _no_track_object(gid, tracked), where,
            ))
    if group.authentication:
        # The value is a secret: the line says where, never what.
        said.append(
            f" ! vrrp {gid} authentication -- review: " + review(
                "version 3 of VRRP has no authentication, so the group is "
                "written with none",
                f"{where}, vrrp {gid} authentication",
            )
        )
    lines = list(said)
    for family, addresses in families:
        lines += [
            f" vrrp {gid} address-family {family}", *addresses, *block, " exit-vrrp",
        ]
    return lines


def _no_track_object(gid: int, tracked: str) -> str:
    """The words for an interface a group tracks that was given no
    object (:func:`_track_objects`)."""
    return (
        f"vrrp {gid} tracks {tracked}, which is given no "
        "track object (a name of more than one word, or "
        f"past the {_TRACK_OBJECTS_MAX} objects IOS-XE "
        "numbers); not written"
    )


def _standby_lines(group: Any, where: str = "") -> list[str]:
    """An HSRP group as IOS-XE writes it: a ``standby <group>`` line for
    each statement (Cisco's HSRP guide: ``standby [group-number] ip
    [ip-address [secondary]]``, ``priority``, ``preempt``,
    ``authentication text`` / ``md5 key-string``, ``mac-address``).

    What is not written is said in a review line, and as a warning of
    the job (:func:`netcanon.migration._said.review`): a key that is
    not one word, a key of another scheme, and the fields an HSRP group
    of IOS-XE has no statement for (a description; tracked interfaces,
    which IOS-XE tracks as objects).

    Args:
        group: The canonical VRRP group, of mode ``hsrp``.
        where: The stanza the lines are in (``interface <name>``), for
            the warnings.

    Returns:
        The group's lines, each with its leading space.
    """
    gid = group.group_id
    lines = [
        f" standby {gid} ip {vip}" + (" secondary" if idx else "")
        for idx, vip in enumerate(group.virtual_ips)
    ]
    lines.extend(f" standby {gid} ipv6 {vip6}" for vip6 in group.virtual_ipv6s)
    if group.priority != 100:
        lines.append(f" standby {gid} priority {group.priority}")
    # Preemption is off by default in HSRP ("that router will not become
    # the active router, even if its priority is higher"), so only the
    # statement that turns it on is written.
    if group.preempt:
        lines.append(f" standby {gid} preempt")
    scheme, _, key = group.authentication.partition(":")
    if group.authentication and scheme in ("md5", "plain") and splits(key):
        lines.append(" ! " + left_out(f"standby {gid} authentication", "Cisco IOS-XE"))
    elif scheme == "md5" and key:
        lines.append(f" standby {gid} authentication md5 key-string {key}")
    elif scheme == "plain" and key:
        lines.append(f" standby {gid} authentication text {key}")
    elif group.authentication:
        # The value is a secret: the line says where, never what.
        lines.append(
            f" ! standby {gid} authentication -- review: " + review(
                why_not_written(group.authentication, "IOS-XE"),
                f"{where}, standby {gid} authentication" if where
                else f"standby {gid} authentication",
            )
        )
    mac = _mac_to_dotted_triplet(group.virtual_mac)
    if mac:
        lines.append(f" standby {gid} mac-address {mac}")
    # An HSRP hello is not a VRRP advertisement (their defaults are 3 and
    # 1 seconds, and HSRP pairs it with a hold time), so an interval
    # other than the canonical default is said, not converted.
    unwritten = [
        name for name, value in (
            ("description", group.description),
            ("track_interfaces", group.track_interfaces),
            ("advertisement_interval", group.advertisement_interval != 1),
        ) if value
    ]
    if unwritten:
        lines.append(" ! review: " + review(
            f"vrrp_groups[{gid}] (HSRP): {', '.join(unwritten)} not written",
            where,
        ))
    if not lines:
        # A group at every default with no address has no line: IOS-XE
        # writes a group only by its statements.
        lines.append(" ! review: " + review(
            f"HSRP group {gid} has no virtual address and no other "
            f"statement to write, so it is not written",
            where,
        ))
    return lines


def _anycast_gateway_lines(
    iface: CanonicalInterface, switch_mac: str, in_a_vni: bool,
) -> list[str]:
    """What makes *iface* a distributed anycast gateway on IOS-XE,
    where its own address is one: ``mac-address <mac>``.

    A Catalyst has no mode for it.  Cisco's guides give the VLAN
    interface the same address and the same MAC on every switch ("BGP
    EVPN VXLAN Configuration Guide", IOS XE 17, "Configuring EVPN VXLAN
    Integrated Routing and Bridging"; "LISP VXLAN Fabric Configuration
    Guide", IOS XE 17.9, "Configuring Fabric Edge Node").  ``fabric
    forwarding`` is NX-OS's, and was written here up to 0.8.2.

    Args:
        iface: The interface.
        switch_mac: The MAC of every gateway of the source device that
            states none of its own (``anycast_gateway_mac``).
        in_a_vni: Whether *iface* is the VLAN interface of a VLAN the
            config gives a VNI.

    Returns:
        The line; a ``! review:`` line where the source states no MAC, a
        second MAC, or no VNI for the interface's VLAN; nothing for an
        interface that is no such gateway.
    """
    macs = dict.fromkeys(
        _mac_to_dotted_triplet(addr.virtual_gateway_mac or switch_mac)
        for addr in iface.ipv4_addresses
        if addr.ip and addr.virtual_gateway_address == addr.ip
    )
    if not macs:
        return []
    stated = [mac for mac in macs if mac]
    lines = [f" mac-address {mac}" for mac in stated[:1]]
    where = f"interface {iface.name}"
    if not stated:
        lines.append(" ! review: " + review(
            "this address is an anycast gateway, the same on every switch, "
            "and the source states no MAC for it; IOS-XE asks for the same "
            "`mac-address <mac>` here on every switch",
            where,
        ))
    elif len(stated) > 1:
        lines.append(" ! review: " + review(
            "the source states another MAC for a further gateway address of "
            "this interface; `mac-address` holds one",
            where,
        ))
    if not in_a_vni:
        lines.append(" ! review: " + review(
            "Cisco describes one address and one `mac-address` on several "
            "switches for a VXLAN fabric, and no VLAN of this interface has a "
            "VNI here; without a fabric, use HSRP or VRRP between the switches",
            where,
        ))
    return lines


def _mac_to_dotted_triplet(mac: str) -> str:
    """Convert canonical colon-hex MAC to Cisco dotted-triplet form.

    Cisco IOS-XE / NX-OS emit MAC addresses in ``aabb.ccdd.eeff`` form;
    the canonical model stores them in colon-hex
    (``aa:bb:cc:dd:ee:ff``).  Returns empty string for malformed input
    so the caller skips the emit rather than poisoning the wire with
    garbage.
    """
    if not mac:
        return ""
    hex_only = re.sub(r"[^0-9a-fA-F]", "", mac).lower()
    if len(hex_only) != 12:
        return ""
    return f"{hex_only[0:4]}.{hex_only[4:8]}.{hex_only[8:12]}"


def _cidr_to_dest_mask(cidr: str) -> tuple[str, str]:
    """Split a ``X.X.X.X/N`` CIDR into ``(network, dotted_mask)``.

    Used by render() for ``ip route DEST MASK GATEWAY`` and
    ``network DEST MASK`` inside DHCP pools — both Cisco syntaxes
    expect dotted-decimal masks.  Tolerates inputs that are already
    in ``DEST MASK`` form (returns them unchanged) and treats
    ``"default"`` / ``"0.0.0.0/0"`` as default-route shorthand.
    """
    if not cidr:
        return ("0.0.0.0", "0.0.0.0")
    if cidr.lower() == "default":
        return ("0.0.0.0", "0.0.0.0")
    if "/" not in cidr:
        # Plain IP — assume host route.
        return (cidr, "255.255.255.255")
    dest, _, prefix_str = cidr.partition("/")
    try:
        prefix = int(prefix_str)
    except ValueError:
        return (dest, "255.255.255.255")
    return (dest, _prefix_to_mask(prefix, vendor="cisco_iosxe_cli"))


def _extract_lag_number(lag_name: str) -> int | None:
    """Pull the numeric tail off a LAG name (``Port-channel10`` → 10,
    ``Trk5`` → 5, ``ae0`` → 0).  Used by render() to emit the
    ``channel-group N mode <X>`` line on member interfaces — Cisco's
    LAG syntax is integer-keyed regardless of the source vendor's
    naming convention.  Returns None for names with no trailing
    digits."""
    # ``(?<!\d)``: see the note in arista_eos/port_names.py.
    m = re.search(r"(?<!\d)(\d+)\s*$", lag_name or "")
    if m is None:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


def _radius_key_text(key: str) -> str:
    """What follows ``key`` for a secret the RADIUS policy let through.

    A value behind ``IOSXE_ENVELOPE`` goes back as the device wrote it
    (``7 <blob>``).  A secret as typed is written as it is, unless it
    begins with digits and white space, which the device and the parser
    read as a type: then ``0`` says that what follows is the secret.
    """
    if key.startswith(IOSXE_ENVELOPE):
        return key[len(IOSXE_ENVELOPE):]
    if re.match(r"^\d+\s", key):
        return f"0 {key}"
    return unwrap_native_secret(key)


def _split_cisco_hash(hashed: str) -> tuple[str, str]:
    """Map a canonical ``hashed_password`` blob into Cisco's
    ``secret <type> <hash>`` two-token form.

    Cisco encrypted-password types:
      * 0 — plaintext (rare; used when operator pastes plaintext)
      * 5 — MD5-crypt
      * 7 — Cisco's reversible XOR (legacy; weak)
      * 8 — PBKDF2-SHA-256
      * 9 — scrypt

    Canonical hashed_password preserves whatever shape the source
    parser captured.  This helper assumes the caller has ALREADY
    consulted :func:`netcanon.migration._user_secrets.is_migratable`
    and confirmed the hash is consumable by IOS-XE — the un-
    migratable path emits a review-comment line above instead of
    calling this function.  Recognised migratable shapes:

      * ``"<type-digit> <hash>"`` (digits 5 / 8 / 9) — round-trip
        form produced by the Cisco parser.  Honours the captured
        type marker.
      * ``"<vendor>:<alg>:<payload>"`` / ``"<alg>:<payload>"`` —
        normalised tagged form.  ``5`` / ``md5crypt`` / ``8`` / ``9``
        map to their corresponding type digit.
      * ``$1$...`` raw — md5crypt → emit ``5 $1$...``
      * ``$8$...`` / ``$9$...`` raw — emit ``8 ..`` / ``9 ..``
      * A typed password, tagged (``arista:plaintext:<pw>``) or not
        → ``secret 0 <pw>``: the payload, never the tag.  It used to
        be the whole string, so an EOS ``secret 0 <pw>`` reached
        IOS-XE as ``secret 0 arista:plaintext:<pw>``, a password
        nobody typed.
    """
    if not hashed:
        return ("0", "")
    # Vendor-tagged forms (``cisco:5:$1$..``, ``md5crypt:$1$..``,
    # ``9:$9$..``).  Use classify_hash for normalisation so we don't
    # duplicate parsing logic.
    algorithm, payload = classify_hash(hashed)
    if algorithm == "plaintext":
        return ("0", payload)
    if algorithm in {"5", "md5crypt"}:
        return ("5", payload or hashed)
    if algorithm == "7":
        return ("7", payload or hashed)
    if algorithm == "8":
        return ("8", payload or hashed)
    if algorithm == "9":
        return ("9", payload or hashed)
    # ``classify_hash`` returns ``("plaintext", ...)`` for raw $1$..
    # blobs (no leading ``5 `` marker, no vendor tag).  Detect and
    # promote to type-5 here so cross-vendor sources that store md5
    # crypt as a bare ``$1$..`` still emit under the right tag.
    if hashed.startswith("$9$"):
        return ("9", hashed)
    if hashed.startswith("$8$"):
        return ("8", hashed)
    if hashed.startswith("$1$"):
        return ("5", hashed)
    # Plaintext literal (only path reachable via the migratable-gate
    # for non-empty values that weren't algorithm-tagged).  IOS-XE
    # ``secret 0`` is the documented form for unhashed passwords; the
    # device hashes on commit.
    return ("0", hashed)


def refuses_snmpv3_user(user, source_vendor: str) -> bool:
    """Whether an SNMPv3 user is written as a review line in place of
    the user, because a key of it cannot be used on Cisco IOS-XE
    (:mod:`netcanon.migration._usm_keys`).

    The renderer asks it, and the codec's
    :meth:`~netcanon.migration.codecs.base.CodecBase.refuses_snmpv3_user`
    asks it of the same tree for the job's warning.
    """
    return bool(user.auth_protocol or user.priv_protocol) and not user_usm_is_migratable(
        user, source_vendor, "cisco_iosxe_cli",
    )
