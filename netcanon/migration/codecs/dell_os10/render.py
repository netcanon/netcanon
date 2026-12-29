"""
Render path for Dell SmartFabric OS10 (canonical tree → ``show
running-configuration`` text).

Public function: :func:`render_intent` — :class:`CanonicalIntent` in,
OS10 CLI text out.

Phase 2 emits the surface Phase 1 parses: the ``! Version`` banner, the
explicit ``ip vrf default`` stanza, named VRF declarations, hostname,
interface stanzas (description / admin state / LAG membership / L2
switchport / mtu / VRF bind / IPv4 + IPv6 CIDR), and static routes;
SNMP, local users, VRRP groups and the management plane (the bare
``ip name-server``, ``ip domain-name``, ``ntp server`` and ``logging
server`` lines: :func:`_render_management_plane`) were added after it.
It stays deliberately tolerant of the canonical surfaces it does NOT
emit: a cross-vendor source tree carrying those renders cleanly,
simply omitting them, and the capability matrix declares each omission
so the migrate-page banner surfaces the gap.

Three inversions of the parse-side traps live here — each one is the
reason the round-trip holds:

* **The native VLAN re-emits as ``switchport access vlan``.**  OS10 has
  no ``switchport trunk native vlan`` line at all (measured: 0
  occurrences), so a trunk's native VLAN can only be written with the
  access-vlan keyword.  Emitting it as anything else would round-trip
  into ``access_vlan`` and invert the port's L2 semantics.

* **The allowed line is the list WITHOUT the native VLAN.**  In the
  tree a trunk's list is everything the port carries, its native VLAN
  among them; OS10's allowed line names the tagged VLANs and its
  access line the untagged one, and one VLAN is never on both
  (``BESIDE_THE_LIST`` in ``NATIVE_VLAN_AND_THE_LIST``,
  :mod:`.._helpers`).  The parser puts the access VLAN back into the
  list, so a trunk comes back as it went.  A native VLAN the list does
  NOT hold is, in the tree, stated and not carried: no access VLAN is
  written for it, and ``no switchport access vlan`` under a
  ``! review:`` line stands in its place.  So does a trunk with NO
  native VLAN, which carries no VLAN untagged: with neither line an
  OS10 trunk is an untagged member of the switch's default VLAN, and
  Dell's pages disagree on what the ``no`` line leaves it with, which
  its review line says.  The parser reads a trunk with the line and
  one with neither as the same tree, so the line comes back for both.
  An interface another record of which states its untagged VLAN -- a
  native VLAN, or an access VLAN -- is not written the line: OS10
  applies an interface's stanzas in turn, and the line would take
  that VLAN back.

* **A ``vrf="management"`` route re-emits as ``management route``**, not
  ``ip route vrf management`` — the inverse of the parse mapping, so the
  management-only default never lands in the global RIB.  An IPv6
  destination falls back to ``ipv6 route vrf management`` because the
  ``management route`` grammar observed in the corpus is IPv4-only;
  re-parse still recovers ``vrf="management"`` either way.

* **SVIs re-emit in the device form ``interface vlan<N>``** (no space,
  lower case) rather than the operator spelling ``Vlan <N>``, matching
  what a real switch prints.

Deliberate non-emissions, each load-bearing for round-trip stability:

* **No stanza is synthesised for a LAG or VLAN that exists only by
  implication.**  A ``port-channel`` known only from a member's
  ``channel-group`` line, or a VLAN known only from switchport
  projection, is reconstructed by the parser from those same member
  lines — emitting a stanza for it would add an interface the source
  tree never had and drift the ``interfaces`` list.  A VLAN that carries
  information the member lines CANNOT encode (a name or an IP) and has
  no SVI does get one, because otherwise that information is lost; this
  cannot fire on a same-vendor round-trip, where a named VLAN always
  came from an SVI's description and therefore already has one.

* **A VLAN's name is its SVI's description.**  OS10 has one label for
  a VLAN (``show vlan`` prints it as the VLAN's ``Description``), and
  the parser reads it as the VLAN's name.  So the name is written as
  the description of the SVI the config has, where that SVI states
  none, as it is on an SVI made for the VLAN.  An SVI with a
  description of its own keeps it -- it is the interface's statement,
  as on RouterOS, whose VLAN interface's one ``comment=`` is the
  interface's -- and a name it does not hold is written in a
  ``! review:`` line of the stanza (:func:`_vlan_names_on_svis`).
  An SVI is what the parser reads as one (:func:`_svi_of`): OS10
  takes ``interface vlan 101`` for ``vlan101``, so a VLAN whose SVI
  the tree spells so is given no second one.

* **``hostname`` is emitted only when set.**  Substituting a default for
  an empty hostname (the NX-OS render does this because its ``vdc``
  wrapper needs a name) would re-parse as that default and drift.

Known fidelity gap, stated rather than papered over: a routed port with
no IP address — an OS10 ``channel-group`` member carrying ``no
switchport`` — re-emits without that line, because the canonical model
has no field for "explicitly routed, no address".  The round-trip is
unaffected (the parser sets no field for it either way) and on a real
device the member port follows its port-channel's mode.  The same gap
exists in the ``cisco_nxos`` render for the same reason.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from ..._bonds import ACTIVE_BACKUP, active_backup_review
from ..._logins import format_remote_login_comment
from ..._one_value import left_out, one_value_tree, splits
from ..._roles import own_role, role_defined_line, same_platform
from ..._routing_instances import with_each_vrf_declared
from ..._said import review, review_line
from ..._time_zones import offset_form
from ..._user_secrets import (
    classify_hash,
    format_empty_hash_comment,
    format_review_comment,
    holds_no_secret,
    is_migratable,
)
from ..._usm_keys import (
    PLAINTEXT,
    protocols_lacked,
    unstated_cipher,
    user_usm_is_migratable,
    user_usm_kind,
)
from ...canonical.intent import CanonicalIntent, CanonicalInterface
from ...canonical.transforms import vlan_interfaces_by_another_name
from ...limits import ticked
from .._helpers import (
    EVERY_OBJECT_IN_NUMBERS,
    TRUNK_ALL,
    a_mode_not_written,
    a_vlan_interface_elsewhere,
    anycast_said,
    client_beside_an_address,
    has_a_global_ipv6,
    ipv6_client_beside_an_address,
    mode_not_written_review,
    mtu_written,
    native_vlan_stated,
    no_trap_community,
    one_interface_named,
    same_vendor_version,
    second_host_line_doubted,
    static_ipv6_by_name,
    switchport_trunk_allowed_value,
    trunk_list_says,
    trunk_list_written,
    trunk_untagged_vlan,
    two_vrfs_by_name,
    two_vrfs_lines,
    v3_group_lines,
    v3_group_not_declared,
    v3_groups_declared,
    v3_trap_host_words,
    v3_trap_user_not_written,
    vrf_on_its_first_record,
    written_as_a_vrf_said,
    written_as_another_protocol,
)
from .._layer_two_ports import ports_in_no_vrf
from .._management_vrf import ManagementVrfs, routes_by_interface
from .._routed_ports import said_routed
from . import parse as _parse
from . import port_names as _port_names

#: Each canonical SNMPv3 authentication protocol OS10 has, as the switch
#: names it after ``auth``: ``md5`` and ``sha`` (SHA-1), and no other
#: (``snmp-server user``, OS10 User Guide 10.5).  A later release that
#: takes more is not established.
_SNMPV3_AUTH = {"md5": "md5", "sha": "sha"}

#: Each canonical SNMPv3 privacy protocol OS10 has, as the switch names it
#: after ``priv``: ``des`` and ``aes`` (AES-128), and no other (the same
#: page).
_SNMPV3_PRIV = {"des": "des", "aes": "aes", "aes128": "aes"}


def snmpv3_protocols_lacked(user) -> list[str]:
    """Each protocol of an SNMPv3 *user* OS10 has no value for
    (:func:`netcanon.migration._usm_keys.protocols_lacked`)."""
    return protocols_lacked(user, _SNMPV3_AUTH, _SNMPV3_PRIV)

#: Synthesised OS10 release stamped into the banner when the source
#: device's own release is unknown.  When the tree was parsed by THIS
#: codec and carries a ``source_version``, that real release is echoed
#: instead — otherwise a same-vendor pass silently relabels the device's
#: config with a constant (#297).  ``source_version`` is metadata-excluded
#: from every comparator, so this is round-trip-invisible.
_DEFAULT_VERSION = "10.5.1.0"

#: Canonical LAG mode → OS10 ``channel-group ... mode`` keyword (inverse
#: of ``parse._OS10_LAG_MODE_MAP``; canonical ``static`` → OS10 ``on``).
_CANON_TO_OS10_LAG_MODE = {
    "active": "active",
    "passive": "passive",
    "static": "on",
    # No active-backup bond on OS10: a static aggregate, said in a
    # review line (netcanon.migration._bonds).
    ACTIVE_BACKUP: "on",
}


def lag_channel(lag_name: str) -> int | None:
    """The port-channel a member of the LAG *lag_name* is written
    into (``channel-group <N>``), or None where OS10 reads the name
    as no port-channel and the member is written with no channel
    line.  The renderer and the job's warning for an active-backup
    LAG (``DellOS10Codec.aggregate_written_for``) both read it."""
    ident = _port_names.classify_port_name(lag_name)
    return ident.index if ident.kind == "lag" else None


#: Interface-kind render order, matching the order a real switch prints
#: (measured on the JetPack dumps): SVIs, then port-channels, then the
#: management port, then physical ethernet, then loopbacks.  Ordering is
#: cosmetic — the round-trip comparator sorts interfaces by name — but
#: matching the device makes diffs reviewable.
_KIND_ORDER: dict[str, int] = {
    "svi": 0,
    "lag": 1,
    "mgmt": 2,
    "physical": 3,
    "breakout": 3,
    "loopback": 4,
}


def _version_token(tree: CanonicalIntent) -> str:
    """The OS10 release to stamp: the device's own when same-vendor and
    known, else the synthetic default (shared helper, review #63)."""
    return same_vendor_version(
        tree, vendor_id="dell_os10", default=_DEFAULT_VERSION,
    )


def _clock_timezone_line(name: str) -> str:
    """OS10's line for the tree's zone *name*.

    UTC and the database's fixed offsets (``Etc/GMT+5``) are written in
    the offset form, which the 10.4 and 10.5 user guides both give and a
    running configuration prints (``clock timezone GMT 0 0``), under a
    label of UTC and the offset (``UTC-5``); whether OS10 takes a sign and
    digits in the label is not established.  Any other name is written
    with ``standard-timezone``, the form the 10.5.0 guide adds for a name
    that keeps summer time (``clock timezone standard-timezone
    Brazil/West``), as it stands.
    """
    form = offset_form(name)
    if form is None:
        return f"clock timezone standard-timezone {name}"
    return f"clock timezone {form}"


def render_intent(tree: CanonicalIntent) -> str:
    """Render a :class:`CanonicalIntent` as Dell OS10 config text."""
    # A name that is not one word where OS10 reads one is written as
    # one, at every place it goes; a gateway is left out with its route,
    # and a domain or a server of the management plane on its own.
    # A description (a VLAN's name is written as its interface's) and
    # the SNMP location and contact are written between quotes, which
    # Dell documents no escape for, so a ``"`` in one is written ``'``.
    # Each is said.  Policy: :mod:`netcanon.migration._one_value`.
    tree, one_value_said = one_value_tree(
        tree, "OS10",
        names=("hostname", "routing_instances[].name"),
        addresses=(
            "domain", "dns_servers", "ntp_servers", "syslog_servers",
            "static_routes[].gateway",
        ),
        no_escape=(
            "interfaces[].description", "vlans[].name", "snmp.location",
            "snmp.contact",
        ),
    )
    # A port of an instance that is no VRF is in none.
    tree, one_value_said = ports_in_no_vrf(tree, one_value_said)
    # A VRF the source uses and does not declare is declared; `management`
    # too, which Dell's guide makes with `ip vrf management`.
    if not same_platform(tree.source_vendor, "dell_os10"):
        tree = with_each_vrf_declared(tree)
    lines: list[str] = []

    # ── Banner ──
    # Only the version line.  A real dump's second line is `! Last
    # configuration change at <timestamp>`, which is deliberately NOT
    # reproduced: it is a timestamp we would have to invent, and it is
    # the exact string that made `cisco_iosxe_cli` claim every Dell
    # config at confidence 95 before PR #475.
    lines.append(f"! Version {_version_token(tree)}")
    lines += [f"! {said}" for said in one_value_said]
    lines.append("!")

    # ── VRFs ──
    # OS10 states the global RIB as an explicit stanza.  Emitting it is
    # deliberate: it costs one line and makes our own output
    # self-identifying — `dell_os10.probe()` scores it 95, and
    # `cisco_iosxe_cli.probe()` defers on it (PR #475), so a rendered
    # Dell config cannot be re-detected as Cisco.
    lines.append("ip vrf default")
    lines.append("!")
    for ri in tree.routing_instances:
        if ri.name.lower() == "default":
            continue
        said = written_as_a_vrf_said(ri, f"ip vrf {ri.name}", with_targets=False)
        if said:
            lines.append(f"! review: {said}")
        lines.append(f"ip vrf {ri.name}")
        lines.append("!")

    # ── Hostname ── (only when set — see module docstring)
    if tree.hostname:
        lines.append(f"hostname {tree.hostname}")
    if tree.timezone:
        lines.append(_clock_timezone_line(tree.timezone))
        lines.append("!")

    # ── Local users ── (device order: accounts sit just below hostname)
    # An account written in a role the source config defines has a
    # comment line for the operator above it: the output does not
    # define the role (:func:`netcanon.migration._roles.role_defined_line`).
    defined = frozenset(tree.roles_defined)
    for user in tree.local_users:
        line = _render_local_user(user, tree.source_vendor)
        if not line.startswith("!") and (note := role_defined_line(
            user, tree.source_vendor, defined, "dell_os10", "exclamation",
        )):
            lines.append(note)
        lines.append(line)
    if tree.local_users:
        lines.append("!")

    # ── VRRP version ── (device order: before the interfaces)
    to_render = _sort_interfaces(_interfaces_to_render(tree))
    two_vrfs = two_vrfs_by_name(to_render)
    to_render = vrf_on_its_first_record(to_render)
    vrrp_version = _switch_vrrp_version(to_render)
    if vrrp_version is not None:
        lines.append(f"vrrp version {vrrp_version}")
        lines.append("!")

    # ── Interfaces ──
    own = same_platform(tree.source_vendor, "dell_os10")
    routes_there = routes_by_interface(
        to_render, filter(_is_a_management_route, tree.static_routes),
        _MANAGEMENT_VRFS.is_the_port,
    )
    lag_mode_by_name = {lag.name: lag.mode for lag in tree.lags}
    untagged_stated = _untagged_stated(tree.interfaces)
    said = said_routed(to_render, _is_a_port)
    client_beside = _ipv6_clients_beside_an_address(to_render)
    _, name_not_written = _vlan_names_on_svis(tree)
    svis = _svis_by_vlan(tree.interfaces)
    for vlan_id, name in vlan_interfaces_by_another_name(tree, svis).items():
        lines.append("! review: " + review(a_vlan_interface_elsewhere(
            vlan_id, name, f"vlan{vlan_id}", "Dell OS10",
        )))
    for iface in to_render:
        lines.extend(_render_interface(
            iface, lag_mode_by_name, untagged_stated,
            vlan_name=name_not_written.get(iface.name, ""),
            vrrp_version=vrrp_version, said=said,
            os10_source=tree.source_vendor == "dell_os10",
            client_beside=client_beside.get(iface.name.lower()),
            two_vrfs=two_vrfs.pop(iface.name.lower(), ()),
            managed="" if own else _MANAGEMENT_VRFS.says(
                iface, routes_there.get(iface.name, ()),
            ),
        ))
        lines.append("!")

    # ── Static routes ──
    for route in tree.static_routes:
        lines.append(_render_static_route(route))
    if tree.static_routes:
        lines.append("!")

    # ── Management plane ── (device order: after the static routes)
    plane = _render_management_plane(tree)
    if plane:
        lines.extend(plane)
        lines.append("!")

    # ── SNMP ── (device order: the snmp-server block sits near the end)
    if tree.snmp is not None:
        snmp_lines = _render_snmp(tree.snmp, tree.source_vendor)
        if snmp_lines:
            lines.extend(snmp_lines)
            lines.append("!")

    return "\n".join(lines) + "\n"


#: What the review line for a value of the management plane that is
#: not written says (after ``! <kind> -- review:``): the forms written
#: here, which the parser reads back, take an address for a name
#: server, an address or a host name for an NTP or syslog server, and
#: a domain name for ``ip domain-name``.  It names the kind and never
#: the value.
_PLANE_LEFT_OUT_REVIEW = (
    "the source gives one that is not {shape}, "
    "which the form written here takes; it is left out, re-create it "
    "on the device"
)

#: How many name servers OS10 takes: "up to three", in the User
#: Guide's ``ip name-server`` (10.4.1.0).
_NAME_SERVERS_AT_MOST = 3

#: What the review line for the resolvers after the third says.
_NAME_SERVERS_REVIEW = (
    "the source gives more resolvers than "
    "the three OS10 takes; those after the third are left out"
)


def _render_management_plane(tree: CanonicalIntent) -> list[str]:
    """The resolvers, the domain, the NTP servers and the syslog
    servers, one a line, in the bare forms the parser reads back
    (``parse._parse_management_plane``) and in the order the committed
    inputs print them: after the static routes, before SNMP.  A value
    the form does not take -- a name server that is not an address, an
    NTP or syslog server that is neither an address nor a host name, a
    domain not shaped as a domain name -- is left out with a review
    line for its kind, and so are the resolvers after the third.  Each
    such line is a warning of the job as well
    (:func:`netcanon.migration._said.review_line`)."""
    out: list[str] = []
    said: list[str] = []

    def servers(what: str, values: list[str], takes, shape: str) -> list[str]:
        written = [value for value in values if takes(value)]
        if len(written) < len(values):
            said.append("! " + review_line(
                what, _PLANE_LEFT_OUT_REVIEW.format(shape=shape),
            ))
        return written

    resolvers = servers(
        "ip name-server", tree.dns_servers, _parse.an_address, "an address",
    )
    if len(resolvers) > _NAME_SERVERS_AT_MOST:
        said.append("! " + review_line("ip name-server", _NAME_SERVERS_REVIEW))
    out.extend(f"ip name-server {value}" for value in resolvers[:_NAME_SERVERS_AT_MOST])
    if tree.domain and _parse.a_domain_name(tree.domain):
        out.append(f"ip domain-name {tree.domain}")
    elif tree.domain:
        said.append("! " + review_line(
            "ip domain-name",
            _PLANE_LEFT_OUT_REVIEW.format(shape="a domain name"),
        ))
    for what, values in (
        ("ntp server", tree.ntp_servers),
        ("logging server", tree.syslog_servers),
    ):
        written = servers(what, values, _parse.a_host, "an address or a host name")
        out.extend(f"{what} {value}" for value in written)
    return said + out


def _render_local_user(user, source_vendor: str = "") -> str:
    """Render one ``username ... password ... role ... priv-lvl ...`` line.

    ``role`` is written as it stands only from a tree read by the OS10
    parser, and otherwise derived from the privilege level (sysadmin
    >= 15, else netoperator): another platform's role is a role OS10
    does not have (:mod:`netcanon.migration._roles`).  An account given
    ``netoperator`` here is written at level 1 at most: Dell's User Guide
    has the switch take no higher one for that role, and a level from 2
    to 14 holds no command of its own on OS10.

    The secret goes through the shared :func:`is_migratable` gate first.
    A hash OS10 cannot consume DROPS the account and leaves a review
    comment instead of being re-emitted — re-emitting it would make the
    digest itself the password, which is the #460 fail-open.

    The ``payload`` (not the raw canonical value) is emitted, so a
    vendor-tagged secret such as ``junos:$6$…`` writes the bare crypt
    string OS10 actually accepts rather than the tag.
    """
    role = own_role(user, source_vendor, "dell_os10")
    level = user.privilege_level
    if not role and level >= 15:
        role = "sysadmin"
    elif not role:
        role, level = "netoperator", min(level, 1)
    # Name, password and role are one word each (OS10 documents them as
    # alphanumeric); the account is left out whole rather than altered.
    # Policy: :mod:`netcanon.migration._one_value`.
    # An account the source gives no password is a review line,
    # never the account without one.
    if user.remote_login is not None:
        return format_remote_login_comment(user, "exclamation", "Dell OS10")
    if holds_no_secret(user.hashed_password):
        return format_empty_hash_comment(
            user.name, comment_syntax="exclamation", target_label="Dell OS10",
        )
    payload = classify_hash(user.hashed_password)[1]
    # A secret this target cannot take at all is the hash gate's to
    # say (below); this asks only of one it would write.
    if splits(user.name) or splits(role) or (
        splits(payload)
        and is_migratable(user.hashed_password, "dell_os10")
    ):
        return "! " + left_out(f"username {user.name}", "Dell OS10")
    algorithm, payload = classify_hash(user.hashed_password)
    if not is_migratable(user.hashed_password, "dell_os10"):
        return format_review_comment(
            user.name, algorithm,
            comment_syntax="exclamation", target_label="Dell OS10",
        )
    return (
        f"username {user.name} password {payload} role {role} "
        f"priv-lvl {level}"
    )


def _render_snmp(snmp, source_vendor: str = "") -> list[str]:
    """Render the ``snmp-server`` block (v2c community + v3 USM users).

    ⚠️ The trailing ``localized`` keyword is a CLAIM about the value: it
    tells the switch the key is already localised against its own engine
    ID.  It is emitted only when the recorded provenance says the key
    actually is one.  Appending it to a passphrase makes the switch derive
    a key from a key, and the user then authenticates nobody — the #471
    same-vendor corruption, which is invisible to a round-trip guard
    because parse→render→parse stays stable while the rendered TEXT is
    wrong.

    Conversely a key bound to ANOTHER agent's engine ID cannot be
    re-localised here at all, so it is refused with a review comment
    rather than installed.  A passphrase is the one portable shape: it is
    emitted WITHOUT the keyword and OS10 localises it on commit.

    Each protocol is written as the switch names it (:data:`_SNMPV3_AUTH`,
    :data:`_SNMPV3_PRIV`), and a user of one it has not (any SHA-2,
    AES-192 or AES-256, 3DES) is a review line in place of the user.
    """
    lines: list[str] = []
    # A community is one word; one that holds white space is left out,
    # with every trap host that would carry it.  OS10 requires the
    # access (``snmp-server community <name> {ro | rw}``): a line without
    # it, as written up to 0.8, is not a command the switch takes.
    for c in snmp.communities:
        if splits(c.community):
            lines.append("! " + left_out("an SNMP community", "Dell OS10"))
        else:
            access = "rw" if c.read_write else "ro"
            lines.append(f"snmp-server community {c.community} {access}")
    if snmp.location:
        lines.append(f'snmp-server location "{snmp.location}"')
    if snmp.contact:
        lines.append(f'snmp-server contact "{snmp.contact}"')
    # OS10 needs `traps version <v> <community|user>`; a bare
    # `snmp-server host <ip>` is rejected AND silently discarded
    # the community.  Authentic corpus form:
    # `snmp-server host 10.0.0.20 traps version 3 priv iicsnmp`.
    # Batfish does not parse OS10, so the independent-parser oracle that
    # surfaced this class on the three Cisco/Arista targets could not see
    # this site -- it was found by reading the render paths.  Where the
    # tree holds no community the host is a review line: none is
    # invented (`no_trap_community`).
    # Each host is sent its own community.  A second host of one
    # address, sent another community, is written under a doubt line:
    # no OS10 page found says whether that line adds a receiver or
    # replaces the first (`second_host_line_doubted`; Dell's OS9 guides
    # say a later line replaces, which is another OS).  A host sent
    # SNMPv3 notifications names its user, and is written only beside
    # that user: the hosts go here, and are made after the users
    # (`_trap_host_lines`).
    hosts_at = len(lines)
    users_written: set[str] = set()
    # Each user written, for the groups declared before them, and what
    # is declared, for each user to be checked against.
    written: list = []
    declared = v3_groups_declared(snmp.v3_users, default="netadmin")
    for user in snmp.v3_users:
        if refuses_snmpv3_user(user, source_vendor):
            kind = user_usm_kind(user, source_vendor)
            lines.append(
                f"! snmpv3 user {user.name} -- review: a {kind} USM key is "
                f"bound to the source agent's engine ID and cannot be re-used "
                f"on Dell OS10; re-create this user and re-key it on the target"
            )
            continue
        # Name, group and both passphrases are one word each here.
        if any(
            splits(v) for v in (
                user.name, user.group, user.auth_passphrase,
                user.priv_passphrase,
            )
        ):
            lines.append(
                "! " + left_out(f"snmpv3 user {user.name}", "Dell OS10")
            )
            continue
        # A privacy key that names no cipher is said in place of
        # the user: written with another cipher, or with none, it
        # is not the user the source holds.
        said = unstated_cipher(user, source_vendor, "dell_os10")
        if said:
            lines.append("! " + said)
            continue
        lacked = snmpv3_protocols_lacked(user)
        if lacked:
            lines.append("! " + review_line(
                f"snmpv3 user {user.name}",
                f"Dell OS10 has no {' and no '.join(lacked)}, and a user "
                f"written with another would not match its manager; "
                f"re-create this user on the target",
            ))
            continue
        # One keyword governs the whole line, so it must describe the
        # LEAST portable key the user carries.
        localised = user_usm_kind(user, source_vendor) != PLAINTEXT
        # The group is declared before the users where the tree states
        # what it grants; where it does not, the user is in a group this
        # output does not declare, and a line says so.
        group = user.group or "netadmin"
        undeclared = v3_group_not_declared(
            user, group, "Dell OS10", declared=declared,
        )
        if undeclared:
            lines.append("! " + undeclared)
        line = f"snmp-server user {user.name} {group} 3"
        if user.auth_protocol:
            auth = _SNMPV3_AUTH[user.auth_protocol.lower()]
            line += f" auth {auth} {user.auth_passphrase}"
            if user.priv_passphrase:
                priv = _SNMPV3_PRIV.get((user.priv_protocol or "").lower(), "aes")
                line += f" priv {priv} {user.priv_passphrase}"
            if localised:
                line += " localized"
        lines.append(line)
        users_written.add(user.name)
        written.append(user)
    lines[hosts_at:hosts_at] = [
        *v3_group_lines(
            written, "3", beside=snmp.v3_users, default="netadmin",
            every_object=EVERY_OBJECT_IN_NUMBERS,
        ),
        *_trap_host_lines(snmp, users_written),
    ]
    return lines


def _trap_host_lines(snmp, users_written: set[str]) -> list[str]:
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
                lines.append("! " + left_out(where, "Dell OS10"))
                continue
            if not community:
                lines.append(no_trap_community("!", where))
                continue
            sent = f"version 2c {community}"
        # `{informs version <v> | traps version <v>}` (OS10 User
        # Guide 10.5.x, `snmp-server host`: v2c and v3 send informs);
        # `informs` is in `where`.
        if host.notification != "inform":
            sent = f"traps {sent}"
        before = written.setdefault(host.address, set())
        if before and sent not in before:
            lines.append(second_host_line_doubted("!", where, "Dell OS10"))
        before.add(sent)
        lines.append(f"{where} {sent}")
    return lines


def _interfaces_to_render(tree: CanonicalIntent) -> list[CanonicalInterface]:
    """Every interface stanza to emit.

    The tree's own interfaces, each SVI with its VLAN's name where it
    states no description (:func:`_vlan_names_on_svis`), plus a
    synthesised SVI for any VLAN that carries a name or an IP address
    but has no ``vlan<N>`` interface.  That synthesis is the ONLY way
    OS10 can express such a VLAN — it has no top-level ``vlan <id>``
    stanza — but it is deliberately withheld from VLANs that carry
    neither, because those are reconstructed from switchport
    membership on re-parse and synthesising one would add an
    interface the source tree never had.

    A VLAN whose interface the tree has under another name
    (:func:`~netcanon.migration.canonical.transforms.vlan_interfaces_by_another_name`)
    is given one without its addresses, which are on that interface.
    """
    existing_svi_ids = set(_svis_by_vlan(tree.interfaces))
    elsewhere = vlan_interfaces_by_another_name(tree, existing_svi_ids)
    synthesised = [
        CanonicalInterface(
            name=f"vlan{vlan.id}",
            description=vlan.name,
            interface_type="ianaift:l3ipvlan",
            ipv4_addresses=[] if vlan.id in elsewhere else list(vlan.ipv4_addresses),
        )
        for vlan in tree.vlans
        if vlan.id not in existing_svi_ids
        and (vlan.name or vlan.ipv4_addresses)
    ]
    named, _ = _vlan_names_on_svis(tree)
    return named + synthesised


def _svi_of(name: str) -> int | None:
    """The VLAN whose SVI the line ``interface <name>`` is, as the
    OS10 parser reads that line, or ``None``.

    The render writes a name as the tree holds it, and OS10 takes
    ``vlan 101`` and ``Vlan 101`` for ``vlan101`` (the parser does
    too).  The classifier reads only ``vlan<N>``: asked instead, an
    AOS-CX ``vlan 101`` was no SVI here, the render made a second
    ``interface vlan101`` for its VLAN, and the description of the
    stanza OS10 applies last was the VLAN's label.  A line that names
    no one interface (``vlan10 5``) the parser takes out, and it is no
    SVI.
    """
    line = f"interface {name}"
    header = _parse._IFACE_RE.match(line)
    if header is None or not one_interface_named(line):
        return None
    svi = _parse._SVI_NAME_RE.match(_parse._iface_name(header))
    return int(svi.group(1)) if svi else None


def _svis_by_vlan(interfaces: list[CanonicalInterface]) -> dict[int, list[int]]:
    """``{VLAN id: [position of each SVI record of it]}``, in the
    order of *interfaces* (a config can hold one interface's stanza
    more than once), by :func:`_svi_of`."""
    out: dict[int, list[int]] = {}
    for pos, iface in enumerate(interfaces):
        vid = _svi_of(iface.name)
        if vid is not None:
            out.setdefault(vid, []).append(pos)
    return out


#: Written in an SVI's stanza, below a description that is not its
#: VLAN's name.  ``{vid}`` and ``{name}`` are the output's.
_NAME_NOT_WRITTEN_REVIEW = (
    "VLAN {vid} is named {name} in the source; OS10 has one "
    "label for a VLAN, this interface's description, which holds the "
    "description the source gives the interface -- choose which to keep"
)


def _vlan_names_on_svis(
    tree: CanonicalIntent,
) -> tuple[list[CanonicalInterface], dict[str, str]]:
    """The tree's interfaces with each VLAN's name on its SVI, and the
    VLAN name of each SVI that keeps a description of its own.

    OS10 has one label for a VLAN, the description of its ``interface
    vlan<N>``, which the parser reads as the VLAN's name.  An SVI of
    the config that states no description is given its VLAN's name as
    one -- on the first of its records, where the config holds its
    stanza more than once.  One that states a description keeps it:
    the last record that states one is what OS10 applies, and where
    that is not the VLAN's name, the name is not configuration on the
    target, and each stanza of the SVI whose description is not the
    name says it in a ``! review:`` line (:func:`_render_interface`).
    Never changes *tree*: an SVI given a description is a copy.

    Args:
        tree: The tree to render.

    Returns:
        ``(interfaces, not_written)``: the tree's interfaces in its
        order, and ``{SVI name: its VLAN's name}`` for each SVI whose
        description is not its VLAN's name.
    """
    interfaces = list(tree.interfaces)
    not_written: dict[str, str] = {}
    name_of: dict[int, str] = {}
    for vlan in tree.vlans:
        name_of.setdefault(vlan.id, vlan.name)
    for vid, positions in _svis_by_vlan(interfaces).items():
        name = name_of.get(vid, "")
        if not name:
            continue
        stated = [pos for pos in positions if interfaces[pos].description]
        if not stated:
            first = positions[0]
            interfaces[first] = interfaces[first].model_copy(
                update={"description": name},
            )
        elif interfaces[stated[-1]].description != name:
            not_written[interfaces[stated[-1]].name] = name
    return interfaces, not_written


def _untagged_stated(interfaces: list[CanonicalInterface]) -> frozenset[str]:
    """The names whose untagged VLAN some record of the tree states: a
    trunk record with a native VLAN (:func:`.._helpers.native_vlan_stated`),
    or an ACCESS record with an access VLAN.

    A config can hold one interface's stanza more than once, and OS10
    applies the stanzas in turn: ``switchport access vlan 10`` in one
    and ``switchport mode trunk`` in the next leave a trunk whose
    untagged VLAN is 10.  A trunk record of such a name that has no
    native VLAN is written no ``no switchport access vlan``, which would
    take that VLAN back.  Only an access record counts: the access VLAN
    a TRUNK record holds beside its own lines is not that trunk's
    untagged VLAN in the tree.
    """
    return native_vlan_stated(interfaces) | frozenset(
        iface.name for iface in interfaces
        if iface.switchport_mode == "access" and iface.access_vlan is not None
    )


def _sort_interfaces(interfaces: list[CanonicalInterface]):
    """Return *interfaces* in OS10 show-output order."""

    def _key(iface: CanonicalInterface):
        ident = _port_names.classify_port_name(iface.name)
        kind_rank = _KIND_ORDER.get(ident.kind, 99)
        nums = (
            ident.stack or 0,
            ident.module or 0,
            ident.port or 0,
            ident.index or 0,
            ident.breakout_lane or 0,
        )
        return (kind_rank, nums, iface.name)

    return sorted(interfaces, key=_key)


#: Written in a stanza whose interface has a static IPv4 address
#: and takes one from a DHCP server as well: the static address is
#: written, and the client is not.
_DHCP_BESIDE_AN_ADDRESS_REVIEW = client_beside_an_address("ip address dhcp")

#: OS10's line for each IPv6 client it has one for, by ``dhcp_client_v6``
#: (Dell's OS10 User Guide 10.5.1 and 10.5.4: both in INTERFACE mode,
#: the first with no parameters; read as search excerpts).
IPV6_CLIENT_LINES = {
    "dhcp6": "ipv6 address dhcp",
    "slaac": "ipv6 address autoconfig",
}

#: Written above ``ipv6 address autoconfig`` for another platform's
#: interface: by Dell's guide the line "sets the interface to Host mode".
_HOST_MODE_REVIEW = (
    "`ipv6 address autoconfig` sets the interface to host mode on OS10, "
    "which the source does not state: if the switch is to route IPv6 "
    "here, write an address in its place"
)


def _ipv6_clients_beside_an_address(
    interfaces: list[CanonicalInterface],
) -> dict[str, CanonicalInterface]:
    """The record that says it, for each interface that is an IPv6 client
    and has a static global address too, by its name in lower case.  An
    interface can be two records of the tree (a source whose parser makes
    a record of each stanza, two ports a map gives one name), and the client
    can be on one and the address on the other: the first record that is
    a client says it, once."""
    static_v6 = static_ipv6_by_name(interfaces)
    found: dict[str, CanonicalInterface] = {}
    for iface in ticked(interfaces):
        name = iface.name.lower()
        if iface.dhcp_client_v6 in IPV6_CLIENT_LINES and has_a_global_ipv6(static_v6.get(name, ())):
            found.setdefault(name, iface)
    return found


def _ipv6_client_lines(
    iface: CanonicalInterface, os10_source: bool,
    client_beside: CanonicalInterface | None = None,
) -> list[str]:
    """The line of the IPv6 client of *iface*, or the review line in its
    place: beside a static global address the client is not written, which
    Dell advises against.  A link-local address is no such address.  A
    client OS10 has no line for is the pipeline's to say
    (``DellOS10Codec.clients_left_out``).

    Args:
        iface: The interface, by its OS10 name.
        os10_source: Whether the config comes from OS10, whose
            ``autoconfig`` means what it does here.
        client_beside: The record that says the client is not written
            (:func:`_ipv6_clients_beside_an_address`), or ``None`` where
            it is.
    """
    form = IPV6_CLIENT_LINES.get(iface.dhcp_client_v6)
    if form is None:
        return []
    where = f"interface {iface.name}"
    if client_beside is not None:
        return [" ! review: " + review(
            ipv6_client_beside_an_address(iface.dhcp_client_v6, form), where,
        )] if client_beside is iface else []
    # The management port forwards nothing, in host mode or not.
    forwards = _port_names.classify_port_name(iface.name).kind not in ("mgmt", "loopback")
    if iface.dhcp_client_v6 == "slaac" and forwards and not os10_source:
        return [" ! review: " + review(_HOST_MODE_REVIEW, where), f" {form}"]
    return [f" {form}"]


#: Written above the allowed line of a trunk of every VLAN.
_EVERY_VLAN_REVIEW = (
    "the source trunk allows every VLAN; OS10 has no word "
    "for that, its VLAN ids end at 4093 and a VLAN must exist before "
    "it is listed -- list the VLANs this trunk is to carry"
)


#: Written above ``no switchport access vlan``, for a trunk whose
#: native VLAN is outside its allowed list.  ``{native}`` is the id
#: the OUTPUT has for that VLAN -- a VLAN map can have renumbered it
#: -- so the line does not call it the source's.
_NATIVE_NOT_CARRIED_REVIEW = (
    " ! review: native VLAN {native} is stated for this trunk and its "
    "allowed list leaves it out, so no untagged VLAN is written for "
    "this port; Dell's pages disagree on whether the next line leaves "
    "an OS10 trunk with no untagged VLAN or with VLAN 1 -- check what "
    "this port is to carry untagged"
)


#: Written above ``no switchport access vlan``, for a trunk that has no
#: native VLAN in the tree: one that carries no VLAN untagged.  Left
#: with neither an access line nor that line, an OS10 trunk is an
#: untagged member of its switch's default VLAN ("By default, native
#: VLAN of a port is the default VLAN ID of the switch.", Dell's "L2
#: mode configuration").  Dell's VLAN-stacking notes reach "pure trunk
#: ports without any access VLAN membership", which "drop any untagged
#: ... traffic", with that line; its command page says the line
#: "resets access VLAN membership on a L2 access or trunk port to VLAN
#: 1".  The line names both readings.  ``{vlan_1}`` is
#: :data:`_VLAN_1_ON_THE_LIST` where the allowed line written below
#: holds VLAN 1, and empty otherwise.
_NO_UNTAGGED_VLAN_REVIEW = (
    " ! review: no untagged VLAN is stated for this trunk; an OS10 "
    "trunk with neither an access line nor the next line is an untagged "
    "member of the switch's default VLAN, and Dell's pages disagree on "
    "whether the next line leaves it with no untagged VLAN or with VLAN "
    "1{vlan_1} -- check what this port is to carry untagged"
)

#: ...and what it adds where the allowed line holds VLAN 1: no Dell
#: example in the 10.5.5-10.6.1 user guides puts VLAN 1 on an allowed
#: line, so what such a trunk does is not established either.
_VLAN_1_ON_THE_LIST = (
    "; no Dell page shows VLAN 1 on an OS10 trunk's allowed line"
)


def _is_a_port(name: str) -> bool:
    """Whether *name* is an OS10 port or port channel, which a config
    says is routed."""
    return "." not in name and _port_names.classify_port_name(name).kind in (
        "physical", "lag",
    )


def _render_switchport_lines(
    iface: CanonicalInterface, untagged_stated: frozenset[str] = frozenset(),
    said: frozenset[str] = frozenset(),
) -> list[str]:
    """The L2 switchport lines for an interface.

    Empty for the inherently-L3 kinds (SVI / loopback / management).
    The trunk branch re-emits the native VLAN with the ``access vlan``
    keyword — OS10's only spelling for it (see module docstring) — and
    the allowed line without it.

    Args:
        iface: The interface.
        untagged_stated: The names whose untagged VLAN some record of
            the tree states, as a native VLAN or in an access record
            (:func:`_untagged_stated`).  A trunk record of such a name
            that has no native VLAN is another stanza of an interface
            that states one, and is written no ``no switchport access
            vlan``: OS10 applies the stanzas in turn, and the line would
            take that VLAN back.
        said: The ports the source says are routed
            (:func:`.._routed_ports.said_routed`).
    """
    kind = _port_names.classify_port_name(iface.name).kind
    if kind in ("svi", "loopback", "mgmt"):
        return []
    out: list[str] = []
    if iface.switchport_mode == "trunk":
        out.append(" switchport mode trunk")
        native = iface.trunk_native_vlan
        untagged = trunk_untagged_vlan(iface.trunk_allowed_vlans, native)
        written = trunk_list_written("dell_os10", iface.trunk_allowed_vlans, native)
        if untagged is not None:
            out.append(f" switchport access vlan {untagged}")
        elif native is not None:
            # Stated and not carried: the list leaves it out.  Written
            # as the access VLAN it would be carried untagged, which
            # is not what the tree says of it.
            out.append(_NATIVE_NOT_CARRIED_REVIEW.format(native=native))
            out.append(" no switchport access vlan")
        elif iface.name not in untagged_stated:
            # No native VLAN: in a tree a parser made, a trunk that
            # carries no VLAN untagged.  With no access line OS10 would
            # make it an untagged member of the switch's default VLAN;
            # the line that takes the access VLAN away is written, under
            # a line that says what Dell's pages say of it -- unless
            # another record of the name states its untagged VLAN.  (The
            # OS10 parser reads both texts as this tree: the line comes
            # back for a trunk that had neither.)
            out.append(_NO_UNTAGGED_VLAN_REVIEW.format(
                vlan_1=_VLAN_1_ON_THE_LIST if 1 in written else "",
            ))
            out.append(" no switchport access vlan")
        # The allowed line names the TAGGED VLANs: the list without
        # the native one.  No VLAN is no line: an OS10 trunk carries
        # no tagged VLAN until a line names one.  Any other list is
        # written as ranges.
        vlist = switchport_trunk_allowed_value(
            "dell_os10", written, coalesce=True,
        )
        if vlist is not None:
            if trunk_list_says(iface.trunk_allowed_vlans) == TRUNK_ALL:
                # Every VLAN, which OS10 cannot be told: it has no
                # word for it, its ids end at 4093, and a VLAN has to
                # exist before a port is put in it.  The range is
                # written as it always was, and the operator is told.
                out.append(" ! review: " + review(
                    _EVERY_VLAN_REVIEW, f"interface {iface.name}",
                ))
            out.append(f" switchport trunk allowed vlan {vlist}")
    elif iface.switchport_mode == "access":
        if iface.access_vlan is not None:
            # A real device prints only this line for an access port —
            # the mode is implied, and the parser infers it back.
            out.append(f" switchport access vlan {iface.access_vlan}")
        else:
            out.append(" switchport mode access")
    elif a_mode_not_written("dell_os10", iface.switchport_mode):
        out.append(" ! review: " + mode_not_written_review("OS10", iface))
    elif (
        iface.ipv4_addresses or iface.ipv6_addresses
        or iface.dhcp_client or iface.dhcp_client_v6
        or iface.name.lower() in said
        or (iface.vrf and iface._no_switchport and _is_a_port(iface.name))
    ):
        # Routed physical / LAG port — OS10 defaults switched ports to
        # L2, so the routed intent must be stated explicitly.  A DHCP
        # client is routed as well, IPv6 included, which is not
        # written, and so is a port with no address that the source
        # says is, or the stanza its VRF is put in.
        out.append(" no switchport")
    return out


def _switch_vrrp_version(interfaces: list[CanonicalInterface]) -> int | None:
    """The VRRP version the output sets the switch to: the version most
    of the groups of *interfaces* state (``vrrp_version``), 3 where as
    many state 2 as 3, and ``None`` where no group states one.

    OS10 has one VRRP version for the whole switch (``vrrp version
    2|3``; ``docs/vendor-research/dell_os10/10-grammar.md`` §7), and a
    group whose source states the other version is said in a review
    line in its stanza (:func:`_render_interface`).  With no version
    stated nothing is written, and the switch runs its own default.
    """
    stated = [
        group.vrrp_version for iface in interfaces for group in iface.vrrp_groups
        if group.vrrp_version is not None
    ]
    if not stated:
        return None
    return max((stated.count(version), version) for version in set(stated))[1]


def _render_interface(
    iface: CanonicalInterface, lag_mode_by_name: dict,
    untagged_stated: frozenset[str] = frozenset(),
    vlan_name: str = "",
    vrrp_version: int | None = None,
    said: frozenset[str] = frozenset(),
    os10_source: bool = False,
    client_beside: CanonicalInterface | None = None,
    two_vrfs: Sequence[str] = (),
    managed: str = "",
) -> list[str]:
    """Render one interface stanza (*said*: see
    :func:`_render_switchport_lines`; *os10_source* and *client_beside*: see
    :func:`_ipv6_client_lines`).

    ``ip vrf forwarding`` precedes ``ip address``, as in Dell's steps:
    OS10 refuses to move an interface that has an address (Dell says so
    of the management VRF).  *two_vrfs*: the VRFs its records state,
    where they are more than one (:func:`.._helpers.two_vrfs_lines`).
    *managed*: what the review line ahead of its VRF says where that is
    the management port's (:data:`_MANAGEMENT_VRFS`).
    *untagged_stated*
    is :func:`_render_switchport_lines`' argument of that name.
    *vlan_name* is the name of the VLAN of an SVI whose description
    OS10 applies is not that name (:func:`_vlan_names_on_svis`): a
    stanza that writes another description says it in a review line.
    *vrrp_version* is the VRRP version the output sets the switch to
    (:func:`_switch_vrrp_version`): a group whose source states the
    other version says so in a review line.
    """
    block = [f"interface {iface.name}"]
    if iface.description:
        # "Spaces between characters are not preserved ... unless you
        # enclose the entire description in quotation marks" (Dell OS10
        # User Guide, ``description (Interface)``); the parser strips
        # them again.
        described = iface.description
        if any(ch.isspace() for ch in described):
            described = f'"{described}"'
        block.append(f" description {described}")
        if vlan_name and iface.description != vlan_name:
            block.append(" ! review: " + review(
                _NAME_NOT_WRITTEN_REVIEW.format(vid=_svi_of(iface.name), name=vlan_name),
                f"interface {iface.name}",
            ))
    block.append(" no shutdown" if iface.enabled else " shutdown")

    if iface.lag_member_of:
        index = lag_channel(iface.lag_member_of)
        if index is not None:
            canonical = lag_mode_by_name.get(iface.lag_member_of, "active")
            mode = _CANON_TO_OS10_LAG_MODE.get(canonical, "active")
            block.append(f" channel-group {index} mode {mode}")
            if canonical == ACTIVE_BACKUP:
                block.append(
                    f" ! {active_backup_review(f'port-channel{index}')}"
                )

    block.extend(_render_switchport_lines(iface, untagged_stated, said))

    if iface.mtu is not None:
        # The link MTU is a frame size: Dell's example puts "tagged
        # members with Link MTU of 1522 and IP MTU of 1500".  Copied as
        # it stood, IOS-XE ``mtu 1500`` was a link MTU that cuts every
        # 1500-byte packet.
        stated = (
            mtu_written("dell_os10", iface.mtu)
            if _port_names.mtu_is_a_frame(iface.name)
            else iface.mtu
        )
        block.append(f" mtu {stated}")
    block.extend(two_vrfs_lines(iface.name, two_vrfs, "ip vrf forwarding", " "))
    if managed:
        block.append(f" ! review: {managed}")
    if iface.vrf:
        block.append(f" ip vrf forwarding {iface.vrf}")
    for addr in iface.ipv4_addresses:
        line = f" ip address {addr.ip}/{addr.prefix_length}"
        if addr.is_secondary:
            line += " secondary"
        block.append(line)
    # ``ip address dhcp``: the interface takes its IPv4 address from
    # a DHCP server (Dell's OS10 guide gives it in INTERFACE mode,
    # from 10.3.0E; the parser reads it back).  Up to 0.8.2 it was
    # not written, and the interface came out with no address.
    if iface.dhcp_client:
        if iface.ipv4_addresses:
            block.append(" ! review: " + review(
                _DHCP_BESIDE_AN_ADDRESS_REVIEW, f"interface {iface.name}",
            ))
        else:
            block.append(" ip address dhcp")
    # A link-local address is said to be one on OS10 (Dell's User Guide,
    # "ipv6 address link-local").  Up to 0.8.2 it was written as a global
    # one.
    for addr in iface.ipv6_addresses:
        kind = " link-local" if addr.scope == "link-local" else ""
        block.append(f" ipv6 address {addr.ip}/{addr.prefix_length}{kind}")
    block.extend(_ipv6_client_lines(iface, os10_source, client_beside))
    # An address that is its own anycast gateway is written as this
    # switch's own, so it is said (:func:`.._helpers.anycast_said`).
    block.extend(
        f" ! review: {said}"
        for said in anycast_said(
            [*iface.ipv4_addresses, *iface.ipv6_addresses], f"interface {iface.name}",
        )
    )

    # ── VRRP groups (Phase 3b) ──
    # OS10 runs REAL VRRP, so a VRRP group renders as itself.  A
    # cross-vendor HSRP or CARP group is written as a VRRP group too, and
    # said so in a review line inside it, which holds the job
    # (:func:`.._helpers.written_as_another_protocol`): the virtual IP is
    # kept, but VRRP does not peer with the routers of the source's group
    # that keep their protocol.  `/interfaces/interface/vrrp-groups/group/mode`
    # is declared lossy for it.
    #
    # Only NON-DEFAULT values are emitted: OS10 preempts by default,
    # advertises every second and defaults priority to 100, so emitting
    # them unconditionally would add lines a real device never prints
    # while round-tripping identically.
    for group in iface.vrrp_groups:
        block.append(" !")
        block.append(f" vrrp-group {group.group_id}")
        said = written_as_another_protocol(
            group, "vrrp", f"interface {iface.name}, vrrp-group {group.group_id}",
        )
        if said:
            block.append(f"  ! review: {said}")
        if group.vrrp_version is not None and group.vrrp_version != vrrp_version:
            # Two versions on one switch: the line above the interfaces
            # sets the version most groups state.
            block.append("  ! review: " + review(
                f"the source states VRRP version {group.vrrp_version} for "
                f"the group, and the switch is written to version "
                f"{vrrp_version}: OS10 has one VRRP version for the whole "
                f"switch, written as the version most of the groups here "
                f"state, so the other routers of this group have to run "
                f"version {vrrp_version} too",
                f"interface {iface.name}, vrrp-group {group.group_id}",
            ))
        for vip in group.virtual_ips:
            block.append(f"  virtual-address {vip}")
        if group.priority != 100:
            block.append(f"  priority {group.priority}")
        if not group.preempt:
            block.append("  no preempt")
        if group.advertisement_interval > 255:
            block.append("  ! review: " + review(
                f"the group advertises every {group.advertisement_interval} "
                "seconds, which is not written: OS10 takes an "
                "advertise-interval of 1 through 255",
                f"interface {iface.name}, vrrp-group {group.group_id}",
            ))
        elif group.advertisement_interval not in (0, 1):
            block.append(f"  advertise-interval {group.advertisement_interval}")
        if group.virtual_ipv6s:
            # OS10 states an IPv6 virtual address in a group of its
            # own (``vrrp-ipv6-group``), which is not written.
            block.append("  ! review: " + review(
                f"the IPv6 virtual addresses of VRRP group "
                f"{group.group_id} are not written: OS10 states them in a "
                f"vrrp-ipv6-group, which the renderer does not write",
                f"interface {iface.name}, vrrp-group {group.group_id}",
            ))
        if group.authentication:
            # OS10 has ``authentication simple-text <key>``, in version 2
            # of VRRP alone, which is a setting of the whole switch
            # (Dell, "VRRP Version 2 and Version 3 in Dell Networking
            # OS10 Switches").  The value is a secret: not shown.
            block.append("  ! review: " + review(
                "the group's authentication key is not written: OS10 takes "
                "one (authentication simple-text) only while the switch runs "
                "VRRP version 2",
                f"interface {iface.name}, vrrp-group {group.group_id}",
            ))
    return block


#: An OS10 interface name a route's next hop writes as its type and
#: number apart: Dell's examples type ``interface vlan 12`` and
#: ``interface ethernet 1/1/5``.  The types are OS10's own, in the lower
#: case the switch prints; a name of another shape (another vendor's,
#: left as it was) is written whole, and the parser reads it back whole.
_ROUTE_INTERFACE_RE = re.compile(r"(ethernet|vlan|port-channel|loopback|mgmt)([0-9][0-9/:.]{0,30})")


def _route_interface_words(name: str) -> str:
    """The words of an ``ip route`` next hop that name interface *name*
    after the keyword ``interface``: its type and number apart where
    it is an OS10 name (:data:`_ROUTE_INTERFACE_RE`), else *name*."""
    match = _ROUTE_INTERFACE_RE.fullmatch(name)
    return f"{match.group(1)} {match.group(2)}" if match else name


#: "You can assign only management interfaces to the management VRF
#: instance" (Dell, *SmartFabric OS10 User Guide*, on the management VRF;
#: read as a search excerpt: Dell's site refused the page itself).  The
#: guide's steps move the management port from the default VRF to that one
#: (``ip vrf management``, ``interface management``); of a third VRF no
#: page read says anything.
_MANAGEMENT_VRFS = ManagementVrfs(
    "Dell OS10", lambda name: _port_names.classify_port_name(name).kind == "mgmt",
    closed={"management": "by Dell's guide"}, own="management",
)


def _is_a_management_route(route) -> bool:
    """Whether *route* is written ``management route``."""
    return (
        route.vrf == "management" and ":" not in (route.destination or "")
        and not route.discards
    )


def _render_static_route(route) -> str:
    """Render one static route.

    A ``management`` route re-emits with OS10's dedicated ``management
    route`` keyword — the inverse of the parse mapping — so it stays out
    of the global RIB.  That grammar is IPv4-only in every capture held,
    so an IPv6 management route falls back to ``ipv6 route vrf
    management``, which re-parses to the same canonical record.

    The next hop is Dell's (SmartFabric OS10 User Guide, "Configure
    static routing"): the address, then ``interface`` and the
    interface's type and number apart, as Dell types them
    (``10.1.1.2 interface vlan 12``; :func:`_route_interface_words`).
    Up to 0.8.2 the interface was written with no keyword and before
    the address (``vlan12 10.1.1.2``), a form Dell does not give.

    The route that discards (:attr:`CanonicalStaticRoute.discards`) is
    out of ``interface null 0``, Dell's null interface (SmartFabric
    OS10 User Guide, ``ip route``); up to 0.8.2 it was out of
    ``Null0``, a name OS10 does not take.  No ``management route`` of
    one is documented, so one of the management VRF is written ``ip
    route vrf management``.
    """
    is_v6 = ":" in (route.destination or "")
    if _is_a_management_route(route):
        # The `management route` grammar carries no administrative
        # distance.  A same-vendor tree can never have one here (OS10
        # emits none, so the parser reads none), and inventing syntax to
        # carry a cross-vendor metric would emit config the device
        # rejects.  Its next hop is written as it was up to 0.8.2.
        nexthop = route.gateway or route.interface
        if route.interface and route.gateway:
            nexthop = f"{route.interface} {route.gateway}"
        return f"management route {route.destination} {nexthop}"

    if route.discards:
        nexthop = "interface null 0"
    else:
        words = [route.gateway] if route.gateway else []
        if route.interface:
            words.append(f"interface {_route_interface_words(route.interface)}")
        nexthop = " ".join(words)

    keyword = "ipv6 route" if is_v6 else "ip route"
    vrf = f" vrf {route.vrf}" if route.vrf else ""
    out = f"{keyword}{vrf} {route.destination} {nexthop}".rstrip()
    if route.metric:
        out += f" {route.metric}"
    return out


def refuses_snmpv3_user(user, source_vendor: str) -> bool:
    """Whether an SNMPv3 user is written as a review line in place of
    the user, because a key of it cannot be used on Dell OS10
    (:mod:`netcanon.migration._usm_keys`).

    The renderer asks it, and the codec's
    :meth:`~netcanon.migration.codecs.base.CodecBase.refuses_snmpv3_user`
    asks it of the same tree for the job's warning.
    """
    return bool(user.auth_protocol) and not user_usm_is_migratable(
        user, source_vendor, "dell_os10",
    )
