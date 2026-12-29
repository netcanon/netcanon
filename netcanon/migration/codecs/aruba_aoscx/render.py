"""
Render path for Aruba AOS-CX (canonical tree → ``show running-config``).

Public function: :func:`render_intent` — :class:`CanonicalIntent` in,
AOS-CX CLI text out.

Emits the supported subset declared in the capability matrix: a
synthesised ``!Version`` banner, hostname, local users (``user <name>
group <group> password ciphertext <blob>``), top-level ``vrf``
declarations, per-id ``vlan`` stanzas (+ name / description), static
routes (a route of a VRF with ``vrf <name>``), and interface stanzas with description / admin-state /
mtu, the L2 switchport surface (``no routing`` + ``vlan access`` / ``vlan
trunk``) for physical + LAG ports, IPv4 (CIDR) / ``vrf attach`` / IPv6
for routed ports, LAG membership (``lag N``), and ``lacp mode`` on the
``interface lag N`` stanzas.  A routed sub-interface of a port or an L3
LAG (``interface 1/1/1.201``, ``interface lag 1.201``) is written with
its 802.1Q tag, ``encapsulation dot1q <VLAN-ID>``; the port or LAG it
rides on is written with no address of its own, which HPE does not take
there, and a ``! review:`` line that gives the source's.  Which interface
has sub-interfaces is read off the names, by the rule the validation
uses (``canonical.transforms.ports_with_sub_interfaces``), so the job
and the output say the same on another vendor's names too.

Phase 4 adds the ``interface vxlan 1`` VTEP — the L2 VLAN↔VNI bindings
(``vni <VNI>`` / nested ``vlan <VLAN>``) plus the switch-level ``source
ip`` (emitted only when the opaque ``source_interface`` parses as an
IPv4 address).

The render path stays deliberately tolerant of the canonical surfaces it
does NOT emit (the per-VLAN L2VNI RD / route-target and Tier-3
protocols): a cross-vendor source tree carrying those
fields renders cleanly, simply omitting them.  The matrix declares each
omission ``unsupported`` so the migrate-page banner surfaces the gap.

AOS-CX grammar notes that shape the output (see
``docs/fixture-research-2015/11-aruba_aoscx.md``):

* Interface names are multi-token (``vlan 11`` / ``lag 1`` / ``1/1/1``);
  :mod:`.port_names` is the single source of truth for the spelling.
* L2 is opt-in: an L2 port emits ``no routing`` + ``vlan access`` /
  ``vlan trunk`` (the INVERSE of NX-OS); a routed port carries a bare
  ``ip address`` with no ``routing`` keyword.  Switchport lines are
  kind-gated to physical + LAG ports.
* A trunk-allowed list of every id (1-4094) is ``vlan trunk allowed
  all``; no other list is.  AOS-CX has no form for a trunk that allows
  NO VLAN (a trunk left with no allowed VLAN carries every VLAN
  there), so such a trunk is written with neither ``vlan trunk`` line
  and a ``! review:`` line that says why.
* Admin-state is emitted explicitly (``no shutdown`` / ``shutdown``) so
  the round-trip is stable regardless of the parser's type-aware default.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Sequence

from ..._bonds import ACTIVE_BACKUP, active_backup_review
from ..._logins import format_remote_login_comment
from ..._one_value import left_out, one_value_tree, splits
from ..._roles import own_role, role_defined_line
from ..._routing_instances import with_each_vrf_declared
from ..._said import review, review_line
from ..._time_zones import aoscx_written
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
    user_usm_is_migratable,
    user_usm_kind,
)
from ...canonical.intent import CanonicalIntent
from ...canonical.transforms import ports_with_sub_interfaces, synthesize_svis_from_vlan_l3
from .._helpers import (
    TRUNK_ALL,
    TRUNK_NONE,
    TRUNK_THAT_STATES_NO_NATIVE,
    V3_NO_ACCESS,
    _coalesce_vlan_ids,
    a_mode_not_written,
    client_on_its_first_record,
    ip_mtu_written,
    mode_not_written_review,
    mtu_that_fits,
    native_vlan_stated,
    same_vendor_version,
    smaller_mtu_review,
    trunk_list_says,
    two_tags_left_out,
    two_vrfs_by_name,
    two_vrfs_lines,
    vni_vlan_not_stated,
    vrf_on_its_first_record,
    vtep_source_address_of,
    wants_no_untagged_vlan,
    written_as_a_vrf_said,
)
from .._layer_two_ports import ports_in_no_vrf
from .._management_vrf import ManagementVrfs
from .._vlan_service import SHUTDOWN, ServiceForms
from .dhcp_clients import client_lines
from .management_plane import DEFAULT_VRF, management_lines
from .management_vrf import MANAGEMENT_VRF, ManagementRoutes, is_the_management_port
from .snmp_trap_hosts import trap_host_lines

#: Synthesised AOS-CX release stamped into the ``!Version`` banner when the
#: source device's own release is unknown.  When the tree was parsed from THIS
#: codec and carries a ``source_version`` (sanitize / AOS-CX→AOS-CX
#: re-render), that real release is echoed instead, so a same-vendor pass
#: doesn't relabel the device with a constant.  The ``!Version ArubaOS-CX``
#: PREFIX is this codec's detection marker and is always preserved; only the
#: release token varies.  Comparator-invisible (``source_version`` is
#: metadata-excluded).  The ``Virtual.`` prefix is the simulator image family.
_DEFAULT_VERSION = "Virtual.10.13.1000"


def _version_token(tree: CanonicalIntent) -> str:
    """The AOS-CX release token to stamp after ``!Version ArubaOS-CX``: the
    device's own when same-vendor and known, else the synthetic default
    (review #63 — shared helper)."""
    return same_vendor_version(
        tree, vendor_id="aruba_aoscx", default=_DEFAULT_VERSION
    )

#: Each canonical SNMPv3 authentication protocol AOS-CX has, as the
#: switch names it after ``auth``: md5, sha (SHA-1), and since 10.13
#: sha224, sha256, sha384 and sha512 (HPE, AOS-CX SNMP/MIB Guide,
#: ``snmpv3 user``).  The output is stamped 10.13 where the source is
#: not an AOS-CX switch.
_SNMPV3_AUTH = {
    "md5": "md5", "sha": "sha", "sha224": "sha224", "sha256": "sha256",
    "sha384": "sha384", "sha512": "sha512",
}

#: Each canonical SNMPv3 privacy protocol AOS-CX has, as the switch names
#: it after ``priv``: des, aes (AES-128), and since 10.13 aes192 and
#: aes256 (the same page).  AOS-CX has no 3DES.
_SNMPV3_PRIV = {
    "des": "des", "aes": "aes", "aes128": "aes", "aes192": "aes192",
    "aes256": "aes256",
}


#: The ``access-level`` of an AOS-CX SNMPv3 user for each grant of its
#: source group the tree carries (``group_access``): ``ro`` reads,
#: ``rw`` reads and writes (HPE, AOS-CX SNMP/MIB Guide of 10.13 and
#: 10.16, ``snmpv3 user``; dated 10.09 by the guides' command history).
#: A user with no MIB view reads every object: a view is what narrows it
#: (the same guides, "SNMP MIB view"), and this output writes none.
_SNMPV3_ACCESS_LEVEL = {"read": "ro", "read-write": "rw"}


def snmpv3_access_level(user, source_vendor: str) -> tuple[str, str | None]:
    """The ``access-level`` *user* is written with (``""`` for none) and
    the review line written above it, or ``None``.

    AOS-CX has no SNMPv3 group: a user reads (``ro``) or reads and
    writes (``rw``), and no guide says which a user that names neither
    has.  A grant to read every object is ``ro``, one to read and write
    it ``rw``.  A user whose group grants it no access, or whose grant
    the tree does not state, is written ``ro``, the narrower of the two,
    and said -- except between two AOS-CX configs, whose user is written
    as it was read (the parser states a grant only from a level the
    line names).
    """
    level = _SNMPV3_ACCESS_LEVEL.get(user.group_access, "")
    if level or source_vendor == "aruba_aoscx":
        return level, None
    return "ro", review_line(
        f"snmpv3 user {user.name}",
        (
            "the source's group grants it no access"
            if user.group_access == V3_NO_ACCESS else
            "the source states no grant of its group that the tree can carry"
        )
        + ", and an AOS-CX user has no group and reads or writes "
        "(access-level ro or rw), so it is written read-only; check what "
        "it may read",
    )


def snmpv3_protocols_lacked(user) -> list[str]:
    """Each protocol of an SNMPv3 *user* AOS-CX has no value for
    (:func:`netcanon.migration._usm_keys.protocols_lacked`)."""
    return protocols_lacked(user, _SNMPV3_AUTH, _SNMPV3_PRIV)


# Which users the switch admits is a setting of the whole switch,
# ``snmpv3 security-level {auth | auth-privacy}``: ``auth-privacy``
# admits only a user with authentication and privacy and is the
# default, ``auth`` admits a user with authentication alone too, and
# the ``no`` form admits any user (HPE, AOS-CX command reference,
# ``snmpv3 security-level``, 10.04 and 10.07, and the SNMP/MIB Guide
# of 10.14, as their text is indexed: the pages refuse an automated
# read).  The syntax of ``snmpv3 user`` takes ``auth`` as optional and
# ``priv`` only after it.  So a user with no authentication is not
# written, and one with no privacy is written with a comment line:
# this output does not change the level of the whole switch.  The
# parser does not read ``snmpv3 security-level``.


def snmpv3_keys_missing(user) -> list[str]:
    """What an SNMPv3 *user* lacks that an AOS-CX user line needs: each
    protocol is written with its key, so a protocol with no key, or a
    privacy key with no protocol, cannot be written whole.

    Args:
        user: The :class:`CanonicalSNMPv3User`, which has an
            authentication protocol.

    Returns:
        A phrase for each thing missing, as a comment line says it;
        empty where the user can be written whole.
    """
    missing = []
    if not user.auth_passphrase:
        missing.append("no authentication key")
    if user.priv_protocol and not user.priv_passphrase:
        missing.append("no privacy key")
    if user.priv_passphrase and not user.priv_protocol:
        missing.append("a privacy key with no privacy protocol")
    return missing


#: ``shutdown`` under a VLAN (HPE, *AOS-CX CLI Bank*, read as a search
#: excerpt); whether VLAN 1 takes it is not said there.
_SERVICE = ServiceForms("aruba_aoscx", "AOS-CX", {SHUTDOWN: ((2, 4094),)})


def render_intent(tree: CanonicalIntent) -> str:
    """Render a :class:`CanonicalIntent` as Aruba AOS-CX config text."""
    # A name that is not one word where AOS-CX reads one is written as
    # one, at every place it goes; a gateway is left out with its
    # route.  Both are said.  Policy: :mod:`netcanon.migration._one_value`.
    # A VLAN's name is not one of them: the switch reads it to the end of
    # the line, and prints one so (``name VLAN 11`` in a committed DCN
    # capture).
    tree, one_value_said = one_value_tree(
        tree, "AOS-CX",
        names=("hostname", "routing_instances[].name"),
        addresses=(
            "domain", "dns_servers", "ntp_servers", "static_routes[].gateway",
        ),
    )
    # A port of an instance that is no VRF is in none.
    tree, one_value_said = ports_in_no_vrf(tree, one_value_said)
    # A management port in a VRF the source names on no line is where its
    # platform keeps it, as ``mgmt`` is here; one the source names stays.
    tree, _ = _MANAGEMENT_VRFS.moved(tree)
    # A VRF the source uses and does not declare is declared, but for the
    # one AOS-CX has for its management port.
    if tree.source_vendor != "aruba_aoscx":
        tree = with_each_vrf_declared(tree, (MANAGEMENT_VRF,), two_tags=False)
    # The port ``mgmt`` with no VRF line is in VRF ``mgmt``, so the
    # global table a source states for it needs a line.
    tree = _MANAGEMENT_VRFS.with_the_global_table_named(tree, "aruba_aoscx")
    hostname = tree.hostname or "switch"
    lines: list[str] = []

    # ── Banner / version ──
    lines.append("!")
    lines.append(f"!Version ArubaOS-CX {_version_token(tree)}")
    lines.append("!export-password: default")
    lines += [f"! {said}" for said in one_value_said]
    lines.append(f"hostname {hostname}")

    # ── Local users (Phase 2) ──
    # An account written in a role the source config defines has a
    # comment line for the operator above it: the output does not
    # define the role (:func:`netcanon.migration._roles.role_defined_line`).
    defined = frozenset(tree.roles_defined)
    for user in tree.local_users:
        line = _render_local_user(user, tree.source_vendor)
        if not line.startswith("!") and (note := role_defined_line(
            user, tree.source_vendor, defined, "aruba_aoscx", "exclamation",
        )):
            lines.append(note)
        lines.append(line)

    # ── SNMP (Phase 2b) ──
    if tree.snmp is not None:
        lines.extend(_render_snmp(tree.snmp, tree.source_vendor))

    # ── The domain, the resolvers and the time servers ──
    # In the ``default`` VRF, the tree's being the global table's; what
    # AOS-CX is not given is a review line (:mod:`.management_plane`).
    lines += management_lines(tree.domain, tree.dns_servers, tree.ntp_servers)
    # The zone, by its name in lower case, as AOS-CX prints it
    # (netcanon/migration/_time_zones.py).
    if tree.timezone:
        lines.append(f"clock timezone {aoscx_written(tree.timezone)}")

    lines.append("!")

    # ── VRF declarations ──
    # Emit in tree order (= source order on a same-vendor round-trip).
    # The round-trip invariant does NOT normalise routing_instances
    # ordering, so re-sorting here would register as canonical drift.
    # The management port's own is not declared (:mod:`.management_vrf`).
    own = tree.source_vendor == "aruba_aoscx"
    management = ManagementRoutes(tree, own)
    for ri in tree.routing_instances:
        stanza = _render_vrf(ri)
        if management.declares(stanza):
            lines.extend(stanza)

    # ── VLANs (one stanza per id, sorted) ──
    lines.extend(
        f"! {said}" for said in _SERVICE.left_in(tree.vlans, tree.source_vendor)
    )
    for vlan in sorted(tree.vlans, key=lambda v: v.id):
        lines.append(f"vlan {vlan.id}")
        if vlan.name:
            lines.append(f"    name {vlan.name}")
        if vlan.description:
            lines.append(f"    description {vlan.description}")
        lines.extend(f"    {line}" for line in _SERVICE.lines(vlan, tree.source_vendor))

    # ── Static routes ──
    lines.extend(f"! {said}" for said in management.said)
    for route in tree.static_routes:
        if not management.is_a_gateway(route):
            lines.append(_render_static_route(route))

    # ── Interfaces (AOS-CX show-output order) ──
    # An address the tree holds on a VLAN record (a Junos ``irb`` unit
    # folded onto its VLAN, an AOS-S VLAN's ``ip address``) with no
    # VLAN interface beside it is written as ``interface vlan <N>``,
    # as EOS and IOS-XE write theirs: AOS-CX states a VLAN's L3 on
    # that interface only.  Non-mutating -- rendered alongside
    # ``tree.interfaces``.
    from . import port_names as _port_names

    synth_svis = synthesize_svis_from_vlan_l3(
        tree,
        name=lambda vid: _port_names.format_port_identity(
            _port_names.PortIdentity(kind="svi", index=vid, original=""),
        ),
    )
    lag_mode_by_name = {lag.name: lag.mode for lag in tree.lags}
    stated = native_vlan_stated(tree.interfaces)
    # The interfaces another is a sub-interface of, which HPE gives
    # no address of their own: by the validation's rule.
    carriers = ports_with_sub_interfaces(tree)
    interfaces = [*tree.interfaces, *synth_svis]
    # The switch prints ``vrf attach`` ahead of the address; no page read
    # says what the line does to an address that is there already.
    two_vrfs = two_vrfs_by_name(interfaces)
    ordered = client_on_its_first_record(
        vrf_on_its_first_record(_sort_interfaces(interfaces)),
    )
    clients = client_lines(ordered, carriers, own=own)
    gateways = management.gateways
    for place, iface in enumerate(ordered):
        # A unit of two tags has no form here; under its outer tag
        # alone it would take another VLAN's frames.
        two_tags = two_tags_left_out(iface, "a sub-interface of one tag")
        if two_tags:
            lines.append("! " + two_tags)
            continue
        lines.extend(_render_interface(
            iface, lag_mode_by_name, tree.anycast_gateway_mac, stated, carriers,
            two_vrfs.pop(iface.name.lower(), ()), clients.get(place, ()), own,
        ))
        if is_the_management_port(iface.name):
            # In its first stanza: a port map can give two ports the name.
            lines.extend(gateways)
            gateways = []

    # ── VTEP (interface vxlan 1) — Phase 4 VXLAN-EVPN ──
    lines.extend(_render_vxlan(tree))

    return "\n".join(lines) + "\n"


def _is_ipv4(value: str) -> bool:
    """Return True iff *value* parses as a literal IPv4 address."""
    try:
        ipaddress.IPv4Address(value)
        return True
    except ValueError:
        return False


def _address_lines(iface, anycast_mac: str) -> list[str]:
    """The ``ip address`` and ``ipv6 address`` lines of a routed
    interface, each address with its active gateway
    (:func:`_gateway_lines`)."""
    lines: list[str] = []
    # The active-gateway MAC written on this interface, a family.
    held: dict[str, str] = {}
    for addr in iface.ipv4_addresses:
        line = f"    ip address {addr.ip}/{addr.prefix_length}"
        if addr.is_secondary:
            line += " secondary"
        lines.append(line)
        if addr.virtual_gateway_address:
            lines.extend(_gateway_lines(iface, "ip", addr, anycast_mac, held))
    # A link-local address has the keyword ahead of it on AOS-CX (HPE's IP
    # Services Guide).  Up to 0.8.2 it was written as a global one.
    for addr in iface.ipv6_addresses:
        kind = "link-local " if addr.scope == "link-local" else ""
        lines.append(f"    ipv6 address {kind}{addr.ip}/{addr.prefix_length}")
        if addr.virtual_gateway_address:
            lines.extend(_gateway_lines(iface, "ipv6", addr, anycast_mac, held))
    return lines


def _gateway_lines(
    iface, family: str, addr, anycast_mac: str, held: dict[str, str],
) -> list[str]:
    """The ``active-gateway`` lines of *addr*'s virtual gateway: its MAC
    (``active-gateway ip mac`` / ``active-gateway ipv6 mac``), then its
    address.

    The MAC is the address's own (``virtual_gateway_mac``: a Junos unit
    states one a family), else the switch's (``anycast_gateway_mac``),
    as the tree's convention has it.  AOS-CX states the MAC under the
    interface, one a family, so a second MAC on one interface and
    family is not written: the first is, and a review line says so.  A
    gateway with no MAC at all is written under a review line: HPE's
    examples set the MAC beside each address, and whether the switch
    takes an address with none is not established.  Up to 0.8.2 a
    per-address MAC was not written, and a gateway with no switch MAC
    was written with no MAC line and nothing said.

    Args:
        iface: The interface the address is on.
        family: ``"ip"`` or ``"ipv6"``, the word after
            ``active-gateway``.
        addr: An address of *iface* with a virtual gateway.
        anycast_mac: The switch's MAC, ``""`` where the tree has none.
        held: The MAC written on *iface*, by family; this call adds
            the first.

    Returns:
        The lines, indented for the interface's stanza.
    """
    where = f"interface {iface.name}"
    vip = addr.virtual_gateway_address
    mac = addr.virtual_gateway_mac or anycast_mac
    lines: list[str] = []
    if not mac:
        lines.append("    ! review: " + review(
            f"the source states no MAC for the active gateway {vip}; "
            f"HPE's examples set one (`active-gateway {family} mac`), "
            f"and whether the switch takes a gateway with none is not "
            f"established: it is written with none",
            where,
        ))
    elif held.setdefault(family, mac) != mac:
        lines.append("    ! review: " + review(
            f"the active gateway {vip} has the MAC {mac}, and AOS-CX "
            f"holds one `active-gateway {family} mac` an interface: it "
            f"is written with {held[family]}",
            where,
        ))
    else:
        lines.append(f"    active-gateway {family} mac {mac}")
    lines.append(f"    active-gateway {family} {vip}")
    return lines


def _addresses_written(iface) -> list[str]:
    """Each address *iface* holds, as ``<ip>/<length>``."""
    held = [f"{a.ip}/{a.prefix_length}" for a in iface.ipv4_addresses]
    return held + [f"{a.ip}/{a.prefix_length}" for a in iface.ipv6_addresses]


def _mgmt_address_lines(iface) -> list[str]:
    """The management port's address lines.

    The switch prints the management port's address as ``ip static
    <address>/<length>`` (both committed inputs that give it one), and
    HPE's hardening guide for AOS-CX 10.x gives that command under
    ``interface mgmt``, beside ``ip dhcp``; neither shows ``ip
    address`` there.  A port that takes its address from DHCP is
    written ``ip dhcp``; otherwise the first IPv4 address is written
    ``ip static``.  No form for another address, or an IPv6 one, is
    established here, so any other address is a comment line with
    ``review:``, which holds the job ``partial``.  Up to 0.8.2 every
    address was written ``ip address`` and a DHCP client was not
    written, in jobs that said ``completed``.
    """
    lines: list[str] = []
    held = [f"{a.ip}/{a.prefix_length}" for a in iface.ipv4_addresses]
    if iface.dhcp_client:
        lines.append("    ip dhcp")
        other = held
    elif iface.ipv4_addresses and not iface.ipv4_addresses[0].is_secondary:
        lines.append(f"    ip static {held[0]}")
        other = held[1:]
    else:
        other = held
    other += [f"{a.ip}/{a.prefix_length}" for a in iface.ipv6_addresses]
    if other:
        lines.append("    ! review: " + review(
            f"the source gives the management port the address {', '.join(other)}; "
            "AOS-CX is written one IPv4 address here (`ip static`) or `ip dhcp`, "
            "and no form for another is established -- set it on the device",
            f"interface {iface.name}",
        ))
    return lines


def _switched_port_review(iface) -> str:
    """The review line of a port the output writes as a switched port
    (``no routing``) that holds an address in the tree.

    HPE's ``ip address`` page for AOS-CX: "Sets an IPv4 address for the
    current layer 3 interface"; its ``routing`` page: the ``no`` form
    makes the interface a layer 2 one.  No HPE page found says what the
    switch does with an address typed on a layer 2 interface, so none
    is written: the port is written as the tree says it switches, with
    its VLANs, and this line gives the address.
    """
    return (
        f"the source gives {iface.name} the address "
        f"{', '.join(_addresses_written(iface))} on a port that switches; "
        "AOS-CX sets an address on a layer 3 interface only, and this port "
        "is written with no routing and its VLANs, so none is written -- "
        "put it on a VLAN interface, or route the port"
    )


def _carrier_review(iface) -> str:
    """The review line of a port or LAG that has sub-interfaces and an
    address of its own.

    HPE's sub-interface guide for AOS-CX says an L3 interface that has
    sub-interfaces takes no IP address configuration, so the address is
    not written, and the line gives what the source had.  The job says
    so too: the validation lists
    ``/interfaces/interface/address-beside-sub-interfaces``.
    """
    return (
        f"review: the source gives {iface.name} the address "
        f"{', '.join(_addresses_written(iface))} beside its sub-interfaces; AOS-CX takes no "
        "address on a port or LAG that has sub-interfaces, so none is "
        "written here -- put it on a sub-interface or on another port"
    )


def _no_source_ip_why(vxlans: list, address: str) -> str:
    """What the review line in place of ``source ip`` says: why the
    tree gives no IPv4 address for it."""
    if address:
        return (
            f"the source's VTEP sends from {address}, which is not an IPv4 "
            "address, and AOS-CX takes an IPv4 address here, so none is "
            "written; give it one"
        )
    named = next((v.source_interface for v in vxlans if v.source_interface), "")
    if named:
        return (
            f"the source's VTEP sends from {named}, and the source config "
            "gives that interface no address, so none is written; give it "
            "the address the VTEP sends from"
        )
    return (
        "no source address of this VTEP is known, so none is written; "
        "give it one"
    )


def _render_vrf(ri) -> list[str]:
    """A ``vrf <name>`` stanza, with its ``rd`` and its ``route-target
    export|import <value> evpn`` lines, one a value, as HPE's *AOS-CX
    10.06 VXLAN EVPN Guide* prints them (``vrf VRF1`` / ``rd 65001:1``
    / ``route-target export 65001:1 evpn`` / ``route-target import
    65001:1 evpn``).

    Only an instance of type ``vrf`` is given them.  Another (an EOS
    or Junos MAC-VRF, a Junos ``virtual-switch``) is written as the
    bare name it always was (``instance-type`` is declared lossy); its
    RD and route-targets are an EVPN instance's, which AOS-CX states
    under ``evpn`` / ``vlan``, a block this codec does not write, and
    given to an L3 VRF they would import routes no VRF of the source
    did.  A review line says they are left out.

    ``rd auto`` (an NX-OS or IOS-XE VRF's) is not written: HPE prints
    ``rd auto`` for an EVPN VLAN (context ``config-evpn-vlan``) and a
    VRF's RD as a value in every example, so the line would be one
    the switch is not known to take.  A review line says so.  A
    route-target ``auto`` is written: the ``route-target ... evpn``
    syntax of a VRF takes ``auto``.
    """
    lines = [f"vrf {ri.name}"]
    if not (ri.route_distinguisher or ri.rt_imports or ri.rt_exports):
        said = written_as_a_vrf_said(ri, f"vrf {ri.name}", with_targets=False)
        return [f"! review: {said}", *lines] if said else lines
    if ri.instance_type != "vrf":
        why = review(
            f"the source's routing instance {ri.name} is of type "
            f"{ri.instance_type}, not a VRF; its rd and route-targets "
            "are an EVPN instance's, which AOS-CX states under evpn / "
            "vlan, and are left out",
            f"vrf {ri.name}",
        )
        return [f"! review: {why}", *lines]
    if ri.route_distinguisher.lower() == "auto":
        why = review(
            f"VRF {ri.name} has rd auto on the source; AOS-CX takes rd "
            "auto for an EVPN VLAN, and a VRF's rd as a value, so it is "
            "not written: give the VRF an rd",
            f"vrf {ri.name}",
        )
        lines.append(f"    ! review: {why}")
    elif ri.route_distinguisher:
        lines.append(f"    rd {ri.route_distinguisher}")
    lines += [f"    route-target export {rt} evpn" for rt in ri.rt_exports]
    lines += [f"    route-target import {rt} evpn" for rt in ri.rt_imports]
    return lines


#: The highest VNI AOS-CX takes (HPE, AOS-CX 10.06 VXLAN EVPN Guide,
#: ``vni``: "Range: 1 to 16777214").
_VNI_MAX = 16777214


def _l3_vni_not_written(ri, taken: set[int]) -> str:
    """Why the L3 VNI of *ri* is not written, or ``""``: a number
    AOS-CX does not take, the L3 VNI of another VRF (*taken*), since
    a ``vni`` sub-block is one VNI, or the default VRF's (HPE: "The
    default VRF should not be configured as an EVPN-enabled VRF";
    the parser reads no L3 VNI of it either)."""
    if ri.name.lower() == DEFAULT_VRF:
        return (
            "the source gives the default VRF an L3 VNI; HPE says the "
            "default VRF should not be an EVPN-enabled VRF on AOS-CX, "
            "so it is not written"
        )
    if not 1 <= ri.l3_vni <= _VNI_MAX:
        return (
            f"the L3 VNI of VRF {ri.name} is not in 1 to {_VNI_MAX}, the "
            "VNIs AOS-CX takes, and is not written"
        )
    if ri.l3_vni in taken:
        return (
            f"the L3 VNI of VRF {ri.name} is the L3 VNI of another VRF "
            "above; it is not written"
        )
    return ""


def _render_vxlan(tree: CanonicalIntent) -> list[str]:
    """Render the ``interface vxlan 1`` VTEP stanza from VXLAN data.

    AOS-CX uses a single VTEP (``vxlan 1``), written ``no shutdown``:
    a VTEP in the tree is one the source runs (an AOS-CX VTEP that is
    down is left out where it is read).  Each L2 VNI emits a ``vni
    <VNI>`` sub-block carrying a nested ``vlan <VLAN>`` (the L2 binding);
    the switch-level ``source ip <X>`` is the tree's ``source_address``
    (:func:`~netcanon.migration.codecs._helpers.vtep_source_address_of`),
    which a source that names an interface fills from that interface's
    first address.  AOS-CX states the VTEP source as an IPv4 address, so
    where the tree holds none (the source states none, names an
    interface the config gives no address, or sends from an IPv6
    address) a review line takes the place of ``source ip`` and says
    which.  Up to 0.8.2 the line was left out with nothing said, unless
    the source was AOS-CX or a VyOS ``source-address``.  Records are
    emitted sorted by ``vlan_id`` so a same-vendor round-trip is stable
    (the real-capture round-trip compares ``vxlan_vnis`` by list equality
    without re-sorting).  Returns an empty list when there is no overlay.

    The L3 VNI of a VRF follows, ``vni <VNI>`` / ``routing`` / ``vrf
    <name>``, as the same guide prints it, in the tree's order of VRFs;
    a VTEP that has only L3 VNIs is written for them (the source
    address is then one no record states, and the review line says
    so).  Up to 0.8.2 no L3 VNI was written.  One that cannot be
    (:func:`_l3_vni_not_written`) is a review line in its place.

    A VNI that is a VLAN's and also a VRF's L3 VNI is the L3 VNI: an
    NX-OS or IOS-XE source carries an L3 VNI on a VLAN of its own
    (``vlan 777`` / ``vn-segment 100777`` beside ``member vni 100777
    associate-vrf``), while an AOS-CX VNI is a VLAN's or a VRF's (HPE:
    "The VNI can be associated with either a VLAN or VRF"), and an L3
    VNI takes no VLAN.  The VLAN's binding is a review line, where
    the L3 VNI is written; where it is not, the binding is.

    A VNI's flood list is a ``vtep-peer <address>`` line each, after
    its ``vlan`` (:func:`_vtep_peer_lines`).  Up to 0.8.2 no flood
    list was written, and the validation said only that the path
    is lossy.
    """
    l3 = [ri for ri in tree.routing_instances if ri.l3_vni is not None]
    if not tree.vxlan_vnis and not l3:
        return []
    source_ip = vtep_source_address_of(tree.vxlan_vnis)
    block = [
        f"! review: {why}"
        for v in sorted(tree.vxlan_vnis, key=lambda x: x.vlan_id)
        if (why := vni_vlan_not_stated(v))
    ]
    block.append("interface vxlan 1")
    if source_ip and _is_ipv4(source_ip):
        block.append(f"    source ip {source_ip}")
    else:
        block.append("    ! " + review_line(
            "source ip", _no_source_ip_why(tree.vxlan_vnis, source_ip),
        ))
    block.append("    no shutdown")
    taken: set[int] = set()
    routed: list[str] = []
    for ri in l3:
        why = _l3_vni_not_written(ri, taken)
        if why:
            routed.append("    ! " + review_line(f"vni {ri.l3_vni}", why))
            continue
        taken.add(ri.l3_vni)
        routed += [f"    vni {ri.l3_vni}", "        routing", f"        vrf {ri.name}"]
    for v in sorted(tree.vxlan_vnis, key=lambda x: x.vlan_id):
        if v.vni in taken:
            block.append("    ! " + review_line(f"vni {v.vni}", (
                f"VNI {v.vni} is VLAN {v.vlan_id}'s and the L3 VNI of a VRF "
                "on the source, where a VLAN carries an L3 VNI; an AOS-CX "
                "VNI is one or the other, so the L3 VNI is written and the "
                "VLAN's binding is not"
                + (
                    f", nor its {len(v.flood_list)} flood peer(s) (an L3 "
                    "VNI takes no `vtep-peer`)"
                    if v.flood_list else ""
                )
            )))
            continue
        block.append(f"    vni {v.vni}")
        block.append(f"        vlan {v.vlan_id}")
        block += _vtep_peer_lines(v.flood_list)
    return block + routed


def _vtep_peer_lines(peers: list[str]) -> list[str]:
    """The ``vtep-peer`` lines of an L2 VNI whose flood list is *peers*.

    HPE, AOS-CX 10.06 VXLAN EVPN Guide, ``vtep-peer``: "Adds a VTEP
    peer to a VNI", context ``config-vni``, an address "in IPv4
    format".  A peer that is not an IPv4 address is a comment line in
    its place, which says it is not written.
    """
    lines = []
    for peer in peers:
        if _is_ipv4(peer):
            lines.append(f"        vtep-peer {peer}")
        else:
            lines.append("        ! " + review_line("vtep-peer", (
                f"the flood peer {peer} is not an IPv4 address, which is "
                "what `vtep-peer` takes; it is not written"
            )))
    return lines


def _render_local_user(user, source_vendor: str = "") -> str:
    """Render ``user <name> group <group> password ciphertext <blob>``.

    ``role`` (the AOS-CX group) is emitted as it stands only from a
    tree read by an AOS-CX parser, and otherwise derived from the
    privilege level (administrators >= 15, else operators): another
    platform's role is a group AOS-CX does not have
    (:mod:`netcanon.migration._roles`).  A user with no stored secret
    is a review line: the bare form is an account with no password.

    The secret passes the shared :func:`is_migratable` gate first.  The
    ``ciphertext`` slot only takes AOS-CX's own device-keyed ``AQB`` blob;
    this codec used to write ANY value there, so every foreign hash produced
    an account nobody could log in to.  Genuine plaintext now uses ``password
    plaintext``; anything else drops the user with a review comment.
    """
    role = own_role(user, source_vendor, "aruba_aoscx") or (
        "administrators" if user.privilege_level >= 15 else "operators"
    )
    # Name, group and password are one word each (a local user's name and
    # password take no spaces); the account is left out whole rather than
    # altered.  Policy: :mod:`netcanon.migration._one_value`.
    # An account the source gives no password is a review line,
    # never the account without one.
    if user.remote_login is not None:
        return format_remote_login_comment(user, "exclamation", "ArubaOS-CX")
    if holds_no_secret(user.hashed_password):
        return format_empty_hash_comment(
            user.name, comment_syntax="exclamation", target_label="ArubaOS-CX",
        )
    payload = classify_hash(user.hashed_password)[1]
    # A secret this target cannot take at all is the hash gate's to
    # say (below); this asks only of one it would write.
    if splits(user.name) or splits(role) or (
        splits(payload)
        and is_migratable(user.hashed_password, "aruba_aoscx")
    ):
        return "! " + left_out(f"user {user.name}", "ArubaOS-CX")
    algorithm, payload = classify_hash(user.hashed_password)
    if not is_migratable(user.hashed_password, "aruba_aoscx"):
        return format_review_comment(
            user.name, algorithm,
            comment_syntax="exclamation", target_label="ArubaOS-CX",
        )
    kind = "plaintext" if algorithm == "plaintext" else "ciphertext"
    return f"user {user.name} group {role} password {kind} {payload}"


def _no_community_answers(snmp) -> list[str]:
    """The lines for an SNMP agent that runs with no community written.

    AOS-CX has a community of its own then: ``public``, read-only, which
    is there until another is made (HPE, AOS-CX SNMP/MIB Guide of 10.14,
    ``snmp-server community``, as its text is indexed).  The output runs
    the agent for the users and the trap hosts it writes, so without
    ``snmp-server snmpv3-only`` it would answer everyone by that name.
    The command is one of 10.10 and later: an earlier release refuses the
    line, and ``public`` answers still.  No page read says whether v1 and
    v2c traps are sent under it, nor that a trap is sent with the agent
    on no VRF.  The comment line says what to do for each; it holds the
    job only where there are such trap hosts, whose traps may be lost.
    """
    place = "snmp-server snmpv3-only"
    why = (
        "no community is translated, and AOS-CX answers a built-in one to "
        "every host while it has no other, so this output accepts SNMPv3 "
        "messages only. A release before 10.10 refuses this line and answers "
        "the built-in community still: configure a community of your own "
        "there, which takes its place"
    )
    if any(not host.v3_user for host in snmp.trap_hosts):
        said = review_line(place, why + (
            ". The v1/v2c trap hosts below may not be sent their traps under "
            "this line: check that they arrive"
        ))
    else:
        said = f"{place} -- review: {why}; check it on the device"
    return [f"! {said}", place]


def _render_snmp(snmp, source_vendor: str = "") -> list[str]:
    """Render AOS-CX ``snmp-server`` + ``snmpv3 user`` lines.

    AOS-CX uses ``system-location`` / ``system-contact`` (not ``location``
    / ``contact``); each protocol is written as the switch names it
    (:data:`_SNMPV3_AUTH`, :data:`_SNMPV3_PRIV`), and a user of one it
    has not (``3des``) is a review line in place of the user.  So is a
    user with no authentication, and one that lacks a key for a protocol
    or a protocol for a key (:func:`snmpv3_keys_missing`); a user with no
    privacy is written under a review line, since the switch's default
    ``snmpv3 security-level`` disables it.  The trap hosts follow the
    users (:func:`.snmp_trap_hosts.trap_host_lines`).  They are the
    global table's, and the switch enables SNMP on no VRF until a line
    names one, so ``snmp-server vrf default`` is written before them;
    and where no community is written, the built-in one is kept from
    answering (:func:`_no_community_answers`).

    ⚠️ The v3 key keyword is a CLAIM about the value.  ``auth-pass
    ciphertext <blob>`` says the value is encrypted under THIS device's key,
    which is true only of a key this switch produced.  This render appended
    ``ciphertext`` to every user whatever the source, so a key belonging to
    another agent (NX-OS ``localizedkey``, Junos ``authentication-key``,
    VyOS ``encrypted-password``, FortiGate ``ENC``) was installed as though
    this switch had encrypted it — it authenticates nobody — and a genuine
    PASSPHRASE was stored as if it already were a blob, which is the case
    that should have worked.  AOS-CX has the portable form: ``auth-pass
    plaintext <passphrase>``, which the switch encrypts itself, and the
    parser already accepts both keywords so the recovered form round-trips.
    Policy: :mod:`netcanon.migration._usm_keys`.
    """
    lines: list[str] = []
    #: Each user written, by name, with the level of its keys.
    written: dict[str, str] = {}
    # The switch enables SNMP on no VRF until ``snmp-server vrf``
    # names one (HPE, AOS-CX SNMP/MIB Guide of 10.13, "Configuring
    # SNMP", as its text is indexed), and the tree's communities,
    # users and trap hosts are answered in the global table.  Up to
    # 0.8.2 the line was not written, and the output answered no one.
    if snmp.communities or snmp.v3_users or snmp.trap_hosts:
        lines.append("snmp-server vrf default")
    answered = False
    # A community is one word ("spaces are not allowed").  Its access is
    # a line of its context, read-only where the context has none.
    for c in snmp.communities:
        if splits(c.community):
            lines.append("! " + left_out("an SNMP community", "ArubaOS-CX"))
            continue
        lines.append(f"snmp-server community {c.community}")
        answered = True
        if c.read_write:
            lines.append("    access-level rw")
    if lines and not answered:
        lines.extend(_no_community_answers(snmp))
    if snmp.location:
        lines.append(f"snmp-server system-location {snmp.location}")
    if snmp.contact:
        lines.append(f"snmp-server system-contact {snmp.contact}")
    for user in snmp.v3_users:
        # A user with no authentication is not written: the switch admits
        # by default only a user with authentication and privacy, and this
        # output does not lower that for the whole switch.  It was left
        # out with no line, in a job that said ``completed``.
        if not user.auth_protocol:
            lines.append("! " + review_line(
                f"snmpv3 user {user.name}",
                "the source gives this user no authentication, and AOS-CX "
                "admits by default only a user with authentication and "
                "privacy (snmpv3 security-level auth-privacy); re-create "
                "this user with keys on the target",
            ))
            continue
        if refuses_snmpv3_user(user, source_vendor):
            kind = user_usm_kind(user, source_vendor)
            lines.append(
                f"! snmpv3 user {user.name} -- review: a {kind} USM key "
                f"belongs to the source agent, so this switch cannot re-use "
                f"it; re-create this user and re-key it on the target"
            )
            continue
        # The user name and both keys are one word each here.
        if any(
            splits(v) for v in (
                user.name, user.auth_passphrase, user.priv_passphrase,
            )
        ):
            lines.append(
                "! " + left_out(f"snmpv3 user {user.name}", "ArubaOS-CX")
            )
            continue
        # A protocol AOS-CX has no value for is not written as another:
        # a user keyed with another hash authenticates no manager, and
        # one encrypted with another cipher is not the user the source
        # holds.
        lacked = snmpv3_protocols_lacked(user)
        if lacked:
            lines.append("! " + review_line(
                f"snmpv3 user {user.name}",
                f"AOS-CX has no {' and no '.join(lacked)}, and a user "
                f"written with another would not match its manager; "
                f"re-create this user on the target",
            ))
            continue
        # Each protocol is written with its key.  A user that has one and
        # not the other was written with an empty slot (``auth-pass
        # plaintext`` and nothing after it), which the switch refuses or
        # prompts for and the parser reads as another keyword; and a
        # privacy key with no protocol was dropped, the user written with
        # no privacy at all.
        missing = snmpv3_keys_missing(user)
        if missing:
            lines.append("! " + review_line(
                f"snmpv3 user {user.name}",
                f"the source gives this user {' and '.join(missing)}, and "
                f"an AOS-CX user line names each protocol with its key; "
                f"re-create this user and key it on the target",
            ))
            continue
        # AES-192 / AES-256 with a hash too short for the key: how AOS-CX
        # extends it is not established, so a source that names its
        # method is written with a line that asks for a check.
        fit = aes_key_fit(user, source_vendor, "aruba_aoscx", "AOS-CX")
        if fit.refused:
            lines.append("! " + fit.refused)
            continue
        if fit.doubted:
            lines.append("! " + fit.doubted)
        # A user with no privacy is written as the source holds it, and
        # said: at the switch's default level it is disabled.
        # What the source's group grants the user, as an access level
        # (:func:`snmpv3_access_level`).  Up to 0.8.2 no level was
        # written, and a user that could write could not, in a job that
        # said nothing.
        access, said = snmpv3_access_level(user, source_vendor)
        if said:
            lines.append("! " + said)
        if not user.priv_protocol:
            lines.append("! " + review_line(
                f"snmpv3 user {user.name}",
                "this user has no privacy, and AOS-CX admits by default "
                "only a user with authentication and privacy (snmpv3 "
                "security-level auth-privacy); it is disabled until the "
                "level is set to auth on the switch",
            ))
        # Claim the value is this device's ciphertext only when it is.  A
        # passphrase goes through ``plaintext`` so AOS-CX encrypts it itself.
        # Each token carries its OWN keyword, so they are resolved
        # independently -- a user can arrive with a portable auth passphrase
        # and a device-bound privacy key.
        auth_kw = (
            "plaintext"
            if classify_usm_key(
                user.auth_passphrase, source_vendor, user.auth_kind,
            ) == PLAINTEXT
            else "ciphertext"
        )
        priv_kw = (
            "plaintext"
            if classify_usm_key(
                user.priv_passphrase, source_vendor, user.priv_kind,
            ) == PLAINTEXT
            else "ciphertext"
        )
        auth = _SNMPV3_AUTH[user.auth_protocol.lower()]
        line = (
            f"snmpv3 user {user.name} auth {auth} "
            f"auth-pass {auth_kw} {user.auth_passphrase}"
        )
        if user.priv_protocol:
            priv = _SNMPV3_PRIV[fit.protocol]
            line += (
                f" priv {priv} priv-pass {priv_kw} {user.priv_passphrase}"
            )
        if access:
            line += f" access-level {access}"
        lines.append(line)
        written[user.name] = "priv" if user.priv_protocol else "auth"
    # The trap hosts after the users, whom a v3 host line names.
    lines.extend(trap_host_lines(snmp, written))
    return lines


def _render_static_route(route) -> str:
    """Render one static route as ``ip route DEST/N GW [distance N] [vrf
    NAME]`` (or ``ipv6 route`` for an IPv6 destination).

    ``destination`` is already CIDR (``X/N``).  Next-hop is the gateway
    IP, or the interface name for a directly-attached next-hop.  A
    non-zero ``metric`` is the administrative distance, written
    ``distance <n>`` as HPE's routing guides give it (``ip route
    10.0.2.0/24 20.0.0.2 distance 4``); up to 0.7.7 it was written as a
    bare number, a form no printout or guide of AOS-CX shows.  AOS-CX
    keys the address family off the keyword: an IPv6 destination uses
    ``ipv6 route`` (``ip route <v6>`` is invalid CLI).  A route of a VRF
    ends ``vrf <name>``, as the switch prints it.  Where a route has
    both, the VRF is written last; no printout of the two together has
    been seen, so the order is not established.

    The route that discards (:attr:`CanonicalStaticRoute.discards`) is
    ``nullroute``, which HPE documents as discarding silently, with no
    ICMP error sent; up to 0.8.2 it was written as a route out of an
    interface called ``Null0``, which AOS-CX does not have.
    """
    if route.discards:
        nexthop = "nullroute"
    else:
        nexthop = route.gateway or route.interface
    # Two-token next-hop ``<iface> <gateway>``: emit BOTH, interface first, per
    # the ``ip route <dest> <iface> <gateway>`` grammar — else a route carrying
    # both fields drops the interface (HEAD-review L1-9 render half).
    if route.interface and route.gateway:
        nexthop = f"{route.interface} {route.gateway}"
    keyword = "ipv6 route" if ":" in (route.destination or "") else "ip route"
    out = f"{keyword} {route.destination} {nexthop}".rstrip()
    if route.metric:
        out += f" distance {route.metric}"
    if route.vrf:
        out += f" vrf {route.vrf}"
    return out


#: AOS-CX has its port ``mgmt`` in a VRF of that name; no page was found
#: that says whether another interface can be in it.
_MANAGEMENT_VRFS = ManagementVrfs(
    "AOS-CX", is_the_management_port, open=frozenset({MANAGEMENT_VRF}), own=MANAGEMENT_VRF,
)


def _render_interface(
    iface,
    lag_mode_by_name: dict,
    anycast_mac: str = "",
    stated: frozenset[str] = frozenset(),
    carriers: frozenset[str] = frozenset(),
    two_vrfs: Sequence[str] = (),
    clients: Sequence[str] = (),
    own: bool = False,
) -> list[str]:
    """Render one interface stanza.  *stated*: the interfaces that have a
    native VLAN in some record (:func:`.._helpers.native_vlan_stated`).
    *carriers*: the interfaces another is a sub-interface of
    (``ports_with_sub_interfaces``), which are written with no address
    (:func:`_carrier_review`).  *two_vrfs*: the VRFs its records state,
    where they are more than one (:func:`.._helpers.two_vrfs_lines`).
    *clients*: the lines of the address it takes from the network
    (:func:`.dhcp_clients.client_lines`).  *own*: whether the source is
    an AOS-CX switch, which has the interface in that VRF already
    (:data:`_MANAGEMENT_VRFS`).

    Switchport handling is kind-aware: only physical / LAG ports, and a
    name the classifier cannot read that holds no address, take the
    L2 ``no routing`` + ``vlan access`` / ``vlan trunk`` surface.  A
    routed port (no switchport mode) emits its IP with no ``routing``
    keyword (routing is the AOS-CX default for an addressed port).  SVIs /
    loopbacks / mgmt are inherently L3.  ``lacp mode`` is emitted on the
    ``interface lag N`` stanza; ``lag N`` membership on the member port.
    An SVI address carrying a ``virtual_gateway_address`` emits the
    ``active-gateway ip mac <mac>`` + ``active-gateway ip <vip>`` anycast
    pair (the MAC is the chassis-wide ``anycast_gateway_mac``).
    """
    from . import port_names as _port_names

    block = [f"interface {iface.name}"]
    if iface.enabled:
        block.append("    no shutdown")
    else:
        block.append("    shutdown")
    if iface.description:
        block.append(f"    description {iface.description}")
    block.extend(two_vrfs_lines(iface.name, two_vrfs, "vrf attach", "    "))
    kind = _port_names.classify_port_name(iface.name).kind
    # ``mtu`` is a port's: the Ethernet payload its frames carry.  HPE's
    # command reference gives it in the context of a port alone, and
    # ``ip mtu`` for a VLAN interface and a sub-interface too, so those
    # two state the size of their packets there and nowhere else.
    ip_mtu_alone = kind == "svi" or _port_names.is_a_sub_interface(iface.name)
    # ``ip mtu`` of a routed interface says the size of its packets
    # below; the larger of the two says what does not fit.
    smaller = smaller_mtu_review(
        "aruba_aoscx", max(iface.mtu or 0, iface.ip_mtu or 0), kind=kind,
    )
    if smaller:
        block.append("    ! review: " + review(smaller, f"interface {iface.name}"))
    if iface.mtu is not None and not ip_mtu_alone:
        block.append(f"    mtu {mtu_that_fits('aruba_aoscx', iface.mtu)}")

    # A name the classifier cannot read (``unknown``) is a port all the
    # same when the tree says it switches: a name left under its source
    # spelling, or one the operator chose in the port map.  Left out
    # here, its VLANs were in no line of the output, with nothing said
    # -- and the parser reads ``vlan access`` under such a name, so the
    # codec lost them on a round trip to itself.  A VLAN interface, a
    # loopback, the management port and the VTEP stay L3.  So does such
    # a name that holds an address: the tree says two things of it, and
    # its address is what the output has always carried -- two committed
    # inputs have such an interface.  A name read as a port or a LAG that
    # switches and holds an address is written as a switched port, and a
    # review line gives the address (:func:`_switched_port_review`).
    holds_an_address = bool(iface.ipv4_addresses or iface.ipv6_addresses)
    is_l2 = iface.switchport_mode in ("access", "trunk") and (
        kind in ("physical", "lag")
        or (kind == "unknown" and not holds_an_address)
    )

    if a_mode_not_written("aruba_aoscx", iface.switchport_mode):
        block.append("    ! review: " + mode_not_written_review("AOS-CX", iface))
    if is_l2:
        # ── L2 switchport ── (the AOS-CX inverse of NX-OS: state ``no
        # routing`` then the VLAN membership).
        block.append("    no routing")
        if iface.switchport_mode == "access":
            if iface.access_vlan is not None:
                block.append(f"    vlan access {iface.access_vlan}")
        else:  # trunk
            says = trunk_list_says(iface.trunk_allowed_vlans)
            if says == TRUNK_NONE:
                # A trunk that allows no VLAN.  AOS-CX has no form
                # for it: when the last VLAN is taken off a trunk the
                # trunk carries every VLAN, and ``vlan trunk native
                # N`` alone makes the switch add ``allowed all``.  So
                # neither ``vlan trunk`` line is written, and the
                # operator is told what the source said.
                native = (
                    "" if iface.trunk_native_vlan is None
                    else f" (native VLAN {iface.trunk_native_vlan})"
                )
                block.append("    ! review: " + review(
                    f"the source trunk allows no VLAN{native}; AOS-CX "
                    "has no form for that (a trunk with no allowed VLAN "
                    "carries every VLAN), so no vlan trunk line is "
                    "written -- list the VLANs this port is to carry, "
                    "or shut it down",
                    f"interface {iface.name}",
                ))
            else:
                if iface.trunk_native_vlan is not None:
                    block.append(
                        f"    vlan trunk native {iface.trunk_native_vlan}"
                    )
                elif iface.name not in stated and wants_no_untagged_vlan(
                    "aruba_aoscx", iface.trunk_allowed_vlans, None,
                ):
                    # No VLAN untagged, on a list that holds VLAN 1:
                    # with no native line VLAN 1 would be this trunk's
                    # native VLAN, and untagged.  ``tag`` sends it
                    # tagged and drops untagged frames, BPDUs aside
                    # (HPE's sentences, on the vendor reference's VLAN
                    # page).
                    default = TRUNK_THAT_STATES_NO_NATIVE["aruba_aoscx"]
                    block.append(f"    vlan trunk native {default} tag")
                if says == TRUNK_ALL:
                    # Every VLAN is the word for it, and only that
                    # list is: ``1-4094`` reads back as 4,094 VLANs.
                    block.append("    vlan trunk allowed all")
                else:
                    allowed = sorted(set(iface.trunk_allowed_vlans))
                    block.append(
                        f"    vlan trunk allowed {_coalesce_vlan_ids(allowed)}"
                    )
        if holds_an_address:
            # A port that switches and holds an address (two committed
            # inputs have one, under a name an entry can give an AOS-CX
            # port's): its address was left out here with nothing said,
            # in a job that could say ``completed``.
            block.append("    ! review: " + review(
                _switched_port_review(iface), f"interface {iface.name}",
            ))
        block.extend(clients)
    else:
        # ── L3 (routed) — vrf bind precedes the address ──
        # A sub-interface's tag first, as in HPE's example
        # (``interface 1/1/1.201``, ``encapsulation dot1q 10``).
        if iface.dot1q_vlan is not None and _port_names.is_a_sub_interface(iface.name):
            block.append(f"    encapsulation dot1q {iface.dot1q_vlan}")
        if iface.vrf and not (
            iface.vrf == MANAGEMENT_VRF and is_the_management_port(iface.name)
        ):
            # (The management port is in its own VRF with no line.)
            managed = "" if own else _MANAGEMENT_VRFS.says(iface)
            if managed:
                block.append(f"    ! review: {managed}")
            block.append(f"    vrf attach {iface.vrf}")
        # The IP MTU is a setting of its own on AOS-CX, 1500 unless
        # a line says otherwise, so a raised ``mtu`` is written with
        # an ``ip mtu`` for the packets it is raised for.
        ip_mtu = ip_mtu_written(
            "aruba_aoscx", iface, stands_for_the_payload=ip_mtu_alone,
        )
        if ip_mtu is not None:
            block.append(f"    ip mtu {mtu_that_fits('aruba_aoscx', ip_mtu)}")
        block.extend(clients)
        if iface.name in carriers and (iface.ipv4_addresses or iface.ipv6_addresses):
            block.append(f"    ! {_carrier_review(iface)}")
        elif _port_names.classify_port_name(iface.name).kind == "mgmt":
            block.extend(_mgmt_address_lines(iface))
        else:
            block.extend(_address_lines(iface, anycast_mac))

    # ── LAG membership (``lag N`` on the member port) ──
    if iface.lag_member_of:
        # ``(?<!\d)``: see the note in arista_eos/port_names.py.
        m = re.search(r"(?<!\d)(\d+)\s*$", iface.lag_member_of)
        if m:
            block.append(f"    lag {m.group(1)}")

    # ── ``lacp mode`` on the ``interface lag N`` stanza ──
    if kind == "lag":
        mode = lag_mode_by_name.get(iface.name, "static")
        if mode in ("active", "passive"):
            block.append(f"    lacp mode {mode}")
        elif mode == ACTIVE_BACKUP:
            # No ``lacp mode`` is a static LAG; AOS-CX has no
            # active-backup bond (netcanon.migration._bonds).
            block.append(f"    ! {active_backup_review(iface.name)}")

    return block


#: Interface-kind render order: SVIs, then physical, then LAGs, then the
#: mgmt port, then loopbacks, then the VTEP.  Unknown kinds sort last.
#: Ordering is cosmetic (the round-trip invariant compares canonical
#: meaning, not text) but matching the device makes diffs reviewable.
_KIND_ORDER: dict[str, int] = {
    "svi": 0,
    "physical": 1,
    "lag": 2,
    "mgmt": 3,
    "loopback": 4,
    "vtep": 5,
}


def _sort_interfaces(interfaces: list):
    """Return *interfaces* in AOS-CX show-output order.

    Keys off ``classify_port_name(name).kind`` then the numeric position
    so e.g. ``1/1/2`` sorts before ``1/1/10`` and ``vlan 2`` before
    ``vlan 10``.
    """
    from . import port_names as _port_names

    def _key(iface):
        ident = _port_names.classify_port_name(iface.name)
        kind_rank = _KIND_ORDER.get(ident.kind, 99)
        nums = (
            ident.stack or 0,
            ident.module or 0,
            ident.port or 0,
            ident.index or 0,
        )
        return (kind_rank, nums, iface.name)

    return sorted(interfaces, key=_key)


def refuses_snmpv3_user(user, source_vendor: str) -> bool:
    """Whether an SNMPv3 user is written as a review line in place of
    the user, because a key of it cannot be used on ArubaOS-CX
    (:mod:`netcanon.migration._usm_keys`).

    The renderer asks it, and the codec's
    :meth:`~netcanon.migration.codecs.base.CodecBase.refuses_snmpv3_user`
    asks it of the same tree for the job's warning.
    """
    return bool(user.auth_protocol) and not user_usm_is_migratable(
        user, source_vendor, "aruba_aoscx",
    )
