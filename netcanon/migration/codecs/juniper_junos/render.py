"""
Render path: emits set-form Junos config from CanonicalIntent.

Public function: :func:`render_intent` — :class:`CanonicalIntent`
in, Junos ``set``-form text out.

Emits the same surfaces the parse path consumes: hostname / domain /
DNS / NTP / syslog (under ``set system``), local users
(``set system login user``), interfaces (with IPv4 / IPv6, MTU,
disable, sub-interface unit splits, access_vlan as per-unit
``vlan-id``), interface-range auto-collapse for >=3 simple
interfaces sharing a (mtu, description, enabled) tuple, LAG
members (``ether-options 802.3ad ae<N>``, and no logical unit on a
member: the bundle's unit carries what its own record states, or what
every member states alike, and what a member states beyond that is a
review line), VLANs
(plus VLAN-to-VNI mappings for VXLAN), switch-options
(``vtep-source-interface`` / ``vxlan-port`` switch-level globals),
routing-instances (instance-type, RD/RT, interface bindings, L3
VNI for EVPN Type-5), routing-options static routes (an IPv6 one
under ``rib inet6.0``), SNMP
(community / location / contact / trap-group / v3 USM users +
VACM groups), apply-groups + group-content for round-trip
fidelity (GAP 9b), **VRRP groups** (nested under ``family inet
address X vrrp-group N`` with priority / preempt / track / auth /
timers; each under the one address of its unit whose subnet holds
it, :func:`_vrrp_placement`; ``protocols vrrp version-3`` for every
group of the device where no fewer of them state version 3 than 2,
:func:`_vrrp_version_3`), and **anycast-gateway** (``family inet address X/M
virtual-gateway-address Y`` and the IPv6 sibling form, plus
per-unit ``virtual-gateway-v4-mac`` / ``virtual-gateway-v6-mac``
after the address block; a gateway that is the unit's own address
is that address and the unit's ``mac``, :func:`_gateway_mac_lines`).  Cross-vendor
``mode="hsrp"`` / ``mode="carp"`` groups silently skip — Junos
has no native HSRP or CARP grammar.

Strings with whitespace or shell-special characters are double-
quoted via :func:`_quote_if_needed`; free-text fields use
:func:`_quote_always`.  Hashes stored under the ``junos:<hash>``
vendor tag get their prefix stripped on render so
``parse(render(tree))`` is a true round-trip.

Cross-vendor user-secret hashes (Cisco type-9 ``9 $9$..``,
FortiGate ``ENC ..``, etc.) cannot be re-used on Junos.  The
``..._user_secrets`` module's :func:`is_migratable` policy gate
decides per-hash whether to emit ``set system login user X
authentication encrypted-password "..."`` or fall back to a
``# user "X" -- review:`` comment line; a user that holds no
password at all is such a line too (``holds_no_secret``).
Junos comments use ``#`` (or ``/* .. */``) so :func:`format_review_comment`
is called with ``comment_syntax="hash"``.  Empty interface stubs
(no IP / no description / no L2 / no LAG / no VRF binding, and
not the parent of any sub-unit) are suppressed entirely; VRF-bound
stubs keep the bare ``set interfaces <name>`` line because Junos's
commit-time validator requires the interface to be defined under
``[edit interfaces]`` before a routing-instance can reference it.

Apply-groups inheritance is wired both ways: parse buckets group
content separately and replays it via the two-pass dispatch in
``parse.py``; render re-emits the captured group bodies + the
``set apply-groups`` statements so the rendered output looks like
hand-written Junos again.

Extracted verbatim from ``codec.py`` during the parse/render split;
behaviour is identical to the prior in-class implementation.  The
codec module's ``render()`` method is now a one-line delegator to
:func:`render_intent`.

Internal helpers (``_split_subiface_name``, ``_quote_if_needed``,
``_quote_always``) and module-level constants (``_QUOTE_NEEDED_RE``,
``_SUBIFACE_RE``) live here because they are render-only.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from collections.abc import Iterator
from typing import Any, NamedTuple

from ..._bonds import ACTIVE_BACKUP, active_backup_review
from ..._derived_values import (
    is_derivation_keyword,
)
from ..._derived_values import (
    review_comment as derived_review_comment,
)
from ..._logins import format_remote_login_comment
from ..._one_value import ADDRESSES, one_value_tree
from ..._primary_address import lowest
from ..._roles import may_operate, own_role, role_defined_line, same_platform
from ..._said import review, review_line
from ..._time_zones import junos_written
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
from ..._vrrp_keys import stored_by_junos, typed_key, why_not_written
from ...canonical.group_lines import without_groups
from ...canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalRoutingInstance,
    CanonicalStaticRoute,
)
from ...canonical.port_names import UNIT_MAX_DIGITS, split_unit
from ...canonical.transforms import (
    TRUNK_ALLOWED_SPECIFICITY_BOUND,
    is_every_vlan,
    vlan_interfaces_by_another_name,
)
from ...limits import charge, ticked
from .._helpers import (
    L3_INSTANCE_TYPES,
    V3_NO_ACCESS,
    a_few_named,
    a_mode_not_written,
    a_vlan_interface_elsewhere,
    client_beside_an_address,
    inform_host_not_written,
    ipv6_client_beside_an_address,
    mode_not_written_review,
    mtu_written,
    no_trap_community,
    no_vtep_source,
    v3_group_not_declared,
    v3_groups_declared,
    v3_trap_user_not_written,
    vtep_source_address_of,
)
from .._management_vrf import ManagementVrfs
from ..base import RenderError
from .dhcp_pools import pool_interfaces, render_pools
from .management_instance import (
    MANAGEMENT_INSTANCE,
    STATEMENT,
    is_put_there_by_the_statement,
    may_be_put_there,
)
from .pools_in_groups import settle, statements_written
from .port_names import (
    TAGGING_STATEMENT_TAGS,
    is_in_the_management_instance,
    logical_unit,
    media_mtu_counts_a_header,
    media_mtu_counts_a_tag,
    takes_vlan_tagging,
)
from .snmp_notify import v3_group_lines, v3_host_lines
from .vlan_names import written_names

logger = logging.getLogger(__name__)


def render_intent(tree: Any) -> str:  # noqa: C901
    """Render a :class:`CanonicalIntent` to Junos ``set``-form text.

    Emits commands in a deterministic order so repeated renders of
    the same tree produce byte-identical output (important for
    diff-based deployment + snapshot compare).

    Order:
        1. ``set system host-name``
        2. ``set system login user ...`` (role + encrypted-password)
        3. ``set interfaces <name> description / disable / unit 0
           family inet address``
        4. ``set vlans <NAME> vlan-id``
        5. ``set routing-options static route`` (an IPv6 route:
           ``set routing-options rib inet6.0 static route``)
        6. ``set snmp community / location / contact / trap-group
           targets``

    Strings with spaces or shell-special chars are double-quoted;
    bare tokens stay unquoted.  Hashes tagged ``junos:<hash>`` get
    their prefix stripped so parse(render(tree)) round-trips.

    Raises:
        RenderError: If *tree* is not a :class:`CanonicalIntent`.  Matches
            the ``CodecBase.render`` contract + the other seven codecs, so
            the pipeline's ``except RenderError`` catches it in the render
            stage instead of mis-bucketing it as an unexpected error.
    """
    if not isinstance(tree, CanonicalIntent):
        raise RenderError(
            "juniper_junos.render: expected CanonicalIntent, got "
            f"{type(tree).__name__}",
            yang_path="/",
        )

    # Materialise port-centric switchport state from VLAN-centric
    # membership lists.  Required for cross-vendor renders from
    # codecs that emit no per-port stanzas (Aruba AOS-S, OPNsense)
    # — without this, a tree whose only L2 information lives in
    # ``CanonicalVlan.tagged_ports`` / ``untagged_ports`` would
    # render zero L2 config on Junos.  Idempotent + additive —
    # same-vendor round-trips where iface fields are already
    # populated are no-ops.  Mirrors the same call in the Cisco
    # IOS-XE CLI render path.  Phase 4 rank-4 finding (~22 cells).
    from ...canonical.transforms import project_vlan_to_switchport
    project_vlan_to_switchport(tree)

    # A name or a text is written between quotes where it needs them;
    # an address is never altered, so one that is not one word is left
    # out and said (a static route whose next hop it is, whole).
    # Policy: :mod:`netcanon.migration._one_value`.
    tree, one_value_said = one_value_tree(
        tree, "Junos", addresses=ADDRESSES,
    )

    out: list[str] = [f"# {said}" for said in one_value_said]

    # --- system ---
    if tree.hostname:
        out.append(f"set system host-name {_quote_if_needed(tree.hostname)}")
    if tree.domain:
        out.append(f"set system domain-name {_quote_if_needed(tree.domain)}")
    if tree.timezone:
        # A name of the tz database, its ``Etc/GMT+N`` as Junos's own
        # ``GMT+N`` (:mod:`netcanon.migration._time_zones`).
        out.append(f"set system time-zone {junos_written(tree.timezone)}")
    for dns in tree.dns_servers:
        out.append(f"set system name-server {dns}")
    for ntp in tree.ntp_servers:
        out.append(f"set system ntp server {ntp}")
    for syslog in tree.syslog_servers:
        out.append(f"set system syslog host {syslog} any any")

    # The one line that puts the management port in its instance; none
    # names the port there (:mod:`.management_instance`).  Written back for
    # a port it may move too, unless an applied group has it.
    in_its_instance = same_platform(tree.source_vendor, "juniper_junos") and any(
        is_put_there_by_the_statement(iface) for iface in tree.interfaces
    )
    if in_its_instance or (
        any(may_be_put_there(iface) for iface in tree.interfaces)
        and STATEMENT not in statements_of_the_groups(tree)
    ):
        out.append(f"set {' '.join(STATEMENT)}")

    # --- login users ---
    defined = frozenset(tree.roles_defined)
    for user in tree.local_users:
        # An account the source gives no password is a review line,
        # not a ``class`` line with no ``authentication``: what Junos
        # lets such an account do is not established here.
        if user.remote_login is not None:
            out.append(format_remote_login_comment(user, "hash", "Junos"))
            continue
        if holds_no_secret(user.hashed_password):
            out.append(format_empty_hash_comment(
                user.name, comment_syntax="hash", target_label="Junos",
            ))
            continue
        # Hash-gate FIRST: when the source hash is unmigratable to
        # Junos, drop the user entirely.  Emitting just the bare
        # ``set system login user X class Y`` line (without any
        # ``authentication encrypted-password`` line) creates a
        # passwordless account at commit time on Junos — strictly
        # worse than the source state.  Mirror Cisco IOS-XE's
        # ``continue``-on-unmigratable pattern (cisco_iosxe_cli/
        # render.py line ~117): emit the review comment naming the
        # user and skip the rest of the user-emit body.  Operator
        # gets an explicit "add it on the device and set its
        # password there" signal without a security regression in
        # the deployed config.
        # Finding #16 in user_smoke_findings.md.
        # Cross-vendor canonical sources tag md5crypt payloads in
        # several shapes (``md5crypt:$1$..``, ``5 $1$..``); the shared
        # _TARGET_ACCEPTS["juniper_junos"] set doesn't include those
        # algorithm tokens, but Junos's commit-time hasher consumes
        # any ``$1$..`` payload natively.  :func:`_is_md5crypt_tagged`
        # widens the migratable set codec-locally so cross-vendor
        # render-into-Junos doesn't drop the user when the source
        # canonical happens to use a tagged form rather than a bare
        # crypt string.  A TYPED password
        # is refused here too: Junos takes one only at the prompt of
        # ``plain-text-password``, and ``encrypted-password "<typed>"``
        # made the typed string the hash (``_TARGET_ACCEPTS`` notes).
        if user.hashed_password and not takes_password(user.hashed_password):
            algorithm, _payload = classify_hash(user.hashed_password)
            out.append(
                format_review_comment(
                    user.name, algorithm, comment_syntax="hash",
                    target_label="Junos",
                )
            )
            continue
        # A class is written as it stands only from a tree read by
        # the Junos parser: another platform's role is a class Junos
        # does not have, or one it has with rights of its own (an
        # IOS-XE privilege-1 ``operator``).  :mod:`netcanon.migration._roles`.
        own = own_role(user, tree.source_vendor, "juniper_junos")
        if own:
            role = own
        elif user.privilege_level >= 15:
            role = "super-user"
        elif may_operate(user, tree.source_vendor):
            # ``operator`` may clear, restart and trace: not what
            # another platform's level 5 gives an account.
            role = "operator"
        else:
            role = "read-only"
        # A class the source config defines is not in this output: a
        # comment line for the operator says so above the account
        # (:func:`role_defined_line`).
        note = role_defined_line(
            user, tree.source_vendor, defined, "juniper_junos", "hash",
        )
        if note:
            out.append(note)
        out.append(
            f"set system login user {_quote_if_needed(user.name)} "
            f"class {_quote_if_needed(role)}"
        )
        if user.hashed_password:
            hsh = user.hashed_password
            if hsh.startswith("junos:"):
                # Native Junos hash — strip the vendor tag and emit
                # verbatim.  Round-trip path: parse stores
                # ``junos:<crypt>``, render strips it back out.  No
                # migratability check needed here — by definition the
                # hash came from a Junos parser.
                out.append(
                    f"set system login user {_quote_if_needed(user.name)} "
                    f"authentication encrypted-password "
                    f"{_quote_always(hsh[len('junos:'):])}"
                )
            else:
                # Foreign-source hash whose algorithm Junos can
                # consume natively (sha512 -> $6$ / md5crypt -> $1$
                # via Junos's commit-time hasher).  Strip the canonical
                # ``vendor:alg:`` prefix and emit just the payload.
                # Unmigratable hashes were already short-circuited
                # via the ``continue`` above.
                _alg, payload = classify_hash(hsh)
                out.append(
                    f"set system login user {_quote_if_needed(user.name)} "
                    f"authentication encrypted-password "
                    f"{_quote_always(payload)}"
                )

    # --- structural collapse detection (render-side auto-
    #     synthesise interface-range blocks for ≥3 interfaces
    #     sharing identical shared-attr tuples) ---
    #
    # Only applies to "simple" interfaces (not sub-interfaces,
    # not VRF-bound, not LAG members) since those have richer
    # per-interface semantics.  Shared attrs we collapse on:
    # mtu + description.  Emit `set interfaces interface-range
    # <auto-name> member <iface>` + one line per shared attr.
    # Per-interface render SUPPRESSES the shared attrs when the
    # interface is a range member.
    # What each Ethernet device whose units carry tags is told about
    # them, written once, before the first of its units' tags.
    tagging = _device_tags(tree.interfaces)
    # A device's media MTU as written: the tree's MTU is the payload,
    # and a Junos media MTU counts the Ethernet header in front of it,
    # and the tags the tagging statement written on it names.
    media_mtu = {
        i.name: _media_mtu_written(
            i.name, i.mtu, TAGGING_STATEMENT_TAGS.get(tagging.statements.get(i.name, ""), 0),
        )
        for i in tree.interfaces
        if i.mtu is not None
    }
    range_emit_by_name: dict[str, list[str]] = {}
    iface_range_membership: dict[str, str] = {}
    collapsed_iface_count = 0
    _candidates: dict[tuple, list[str]] = {}
    for iface in tree.interfaces:
        # Skip sub-interfaces (they emit under parent/unit).
        _parent, _unit = _split_subiface_name(iface.name)
        if _parent is not None and _unit is not None:
            continue
        # Skip VRF-bound interfaces (per-VRF semantics matter
        # too much to auto-collapse across them).
        if iface.vrf:
            continue
        # Skip access-vlan / dot1q-tagged / switchport / trunk-configured
        # interfaces.  Collapse only ROUTED or BARE interfaces.
        if (
            iface.access_vlan is not None
            or iface.dot1q_vlan is not None
            or iface.switchport_mode is not None
            or iface.trunk_allowed_vlans
        ):
            continue
        # Collapse key: (mtu, description, enabled).  We DON'T
        # include IP addresses — those are per-interface.
        key = (media_mtu.get(iface.name), iface.description, iface.enabled)
        # Skip all-default tuples — nothing worth collapsing.
        if key == (None, "", True):
            continue
        _candidates.setdefault(key, []).append(iface.name)
    # Promote candidate groups with ≥3 members into
    # interface-range emissions.
    _next_range_id = 1
    for key, members in sorted(_candidates.items(), key=lambda kv: (
        # Sort by member count descending so AUTO-RANGE-1 is the
        # biggest group.
        -len(kv[1]), sorted(kv[1])[0] if kv[1] else "",
    )):
        if len(members) < 3:
            continue
        range_name = f"AUTO-RANGE-{_next_range_id}"
        _next_range_id += 1
        lines: list[str] = []
        for m in members:
            lines.append(
                f"set interfaces interface-range {range_name} "
                f"member {m}"
            )
            iface_range_membership[m] = range_name
        mtu, description, enabled = key
        if description:
            lines.append(
                f"set interfaces interface-range {range_name} "
                f"description {_quote_always(description)}"
            )
        if mtu is not None:
            lines.append(
                f"set interfaces interface-range {range_name} "
                f"mtu {mtu}"
            )
        if not enabled:
            lines.append(
                f"set interfaces interface-range {range_name} "
                f"disable"
            )
        range_emit_by_name[range_name] = lines
        collapsed_iface_count += len(members)

    # Emit interface-range blocks FIRST so operators see the
    # shared config before per-interface specifics.
    for _rname, lines in range_emit_by_name.items():
        out.extend(lines)

    # --- L2 / LAG / SVI lookups (Phase 4 rank-4) ---
    #
    # A member of ``family ethernet-switching vlan members`` is a
    # VLAN's name, an id or a range of ids.  The VLANs this output
    # defines are written by name, and by the one name the ``set vlans``
    # block below gives each of them (:mod:`.vlan_names`).
    vlan_name_by_id, vlans_named_otherwise = written_names(
        tree.vlans, junos=tree.source_vendor == "juniper_junos",
    )

    # LAG mode lookup so we know whether to emit ``lacp active /
    # passive`` or static (no LACP).  LAG name is the canonical-side
    # vendor-native name (Cisco/Arista ``Port-Channel10``,
    # Aruba/AOS-S ``Trk1``, MikroTik ``bond1``).  Map to Junos's
    # ``ae<N>`` form, one number a bundle (:func:`_bundle_numbers`).
    lag_mode_by_canonical_name = {
        lag.name: (lag.mode or "active") for lag in tree.lags
    }
    ae_numbers = _bundle_numbers(tree)
    lag_ae_by_canonical_name = {
        bundle: f"ae{number}" for bundle, number in ae_numbers.items()
    }

    # A member link of an aggregated Ethernet bundle takes no logical
    # unit: Junos refuses a ``unit`` on a port that has ``802.3ad
    # ae<N>`` ("logical unit is not allowed on aggregated links"), and
    # the bundle's own unit carries its VLANs and its addresses.  So a
    # member is written with its physical settings and its bundle,
    # and nothing of a unit.  What the bundle carries at Layer 2 is
    # what its own record states, or -- where that is nothing -- what
    # every member states alike, which the bundle is then written
    # with (``_what_each_bundle_carries``).  A member that states
    # anything else of a unit is said in a review line.
    bundle_layer2, lent = _what_each_bundle_carries(tree)
    lent_to_record = {
        record: member for record, member in lent.values() if record is not None
    }

    # --- empty-interface elision predicate ------------------------
    #
    # When an interface carries zero canonical content (no L3 IPs,
    # no description, no MTU, enabled, no L2 / LAG state), the only
    # value of emitting ``set interfaces <name>`` is to declare the
    # interface so a *routing-instance* binding can reference it,
    # OR because there are sub-units (``<name>.<vid>``) that need a
    # parent stub on reparse to keep the canonical-iface list stable.
    # Cisco IOS-XE ``vrf forwarding Mgmt-vrf`` translates into
    # ``iface.vrf="Mgmt-vrf"`` on the canonical side, which triggers
    # a ``set routing-instances Mgmt-vrf interface <name>.0`` line
    # below — Junos's commit-time validator requires the interface
    # to be defined under ``[edit interfaces]`` before that
    # reference resolves (KB: "Interface must already be defined
    # under [edit interfaces]").  Without that VRF binding (and
    # without any sub-units), an empty stub is pure noise in the
    # rendered config.  Issue #9 in user_smoke_findings.md.
    # A management port of another platform's VRF is bound to no
    # instance here (:func:`_bound_to_an_instance`).
    as_the_source = same_platform(tree.source_vendor, "juniper_junos")
    iface_is_vrf_bound: dict[str, bool] = {
        i.name: _bound_to_an_instance(i, as_the_source) for i in tree.interfaces
    }
    # Names that show up as the parent of an ``<name>.<unit>`` sub-
    # interface — e.g. ``irb`` is the parent of ``irb.100``.
    # Junos parse creates BOTH a parent-name canonical and a unit
    # canonical for ``set interfaces <parent> unit <N> ...`` lines
    # (the parent is bodyless when no per-iface attrs land on it),
    # so a stable parse->render->parse cycle requires the parent
    # stub to be re-emitted.
    iface_has_subunits: set[str] = set()
    # A device's own MTU, which a unit's family MTU has to fit in.
    mtu_of: dict[str, int | None] = {i.name: i.mtu for i in tree.interfaces}
    for i in tree.interfaces:
        if "." in i.name:
            parent_name = i.name.rsplit(".", 1)[0]
            iface_has_subunits.add(parent_name)

    # The VLANs whose VNI is written with them: an anycast gateway's.
    # (A Junos source says itself what its gateways stand on.)
    in_a_vni = None if tree.source_vendor == "juniper_junos" else {
        vlan.id for vlan in tree.vlans
    } & {
        record.vlan_id for record in tree.vxlan_vnis if not record.vlan_derived
    }

    # --- interfaces ---
    # One VRRP version for every group of the device
    # (:func:`_vrrp_version_3`); its statement follows the LAG stanzas.
    version_3 = _vrrp_version_3(tree)
    for iface in tree.interfaces:
        name = iface.name
        has_renderable_attr = (
            bool(iface.description)
            or (not iface.enabled)
            or bool(iface.ipv4_addresses)
            or bool(iface.ipv6_addresses)              # GAP-EVPN-3
            or iface.dhcp_client                       # sub-finding 9b
            or iface.dhcp_client_v6 in _IPV6_CLIENT_TYPE
        )
        # Structural collapse: if this interface is a member of
        # an auto-synthesised range, suppress the shared-attr
        # emission (description + mtu + disable).  Per-interface
        # specifics (IP addresses) still emit.
        is_range_member = name in iface_range_membership
        emit_description = (
            bool(iface.description) and not is_range_member
        )
        emit_mtu = (iface.mtu is not None) and not is_range_member
        emit_disable = (not iface.enabled) and not is_range_member
        # GAP 4: sub-interface naming.  The parse side materialises
        # ``set interfaces <parent> unit N ...`` (N>0) as a
        # CanonicalInterface named ``<parent>.<N>``.  Render has to
        # split the compound name back into parent + unit so the
        # emitted set-lines use Junos's native grammar.
        #
        # Every ``<parent>.<N>`` is split the same way (``lo0.10``,
        # ``st0.100``, ``ae1.10``, ``irb.10`` -- ``irb.10`` IS ``irb
        # unit 10``): no Junos interface has a dot in its name, and
        # ``set interfaces lo0.10 unit 0`` is refused at commit.  A
        # unit 0 is split by ``_split_subiface_name`` only of a device
        # that takes a tagging statement; ``irb.0`` / ``vlan.0`` are
        # taken here by
        # ``_LOGICAL_SVI_NAME_RE`` (Issue #3 in
        # ``user_smoke_findings.md``), and any other ``<name>.0`` is
        # written as a name.
        parent, unit_num = _split_subiface_name(name)
        if parent is None or unit_num is None:
            m = _LOGICAL_SVI_NAME_RE.match(name)
            if m is not None:
                parent = m.group("parent")
                unit_num = int(m.group("unit"))
        if parent is not None and unit_num is not None:
            # Sub-interface — emit under parent / unit <N>.
            # GAP 7: include the routed-subif 802.1Q tag (dot1q_vlan)
            # in the "renderable" predicate so a bare sub-interface
            # carrying only a vlan-id (no description / no IP) still
            # emits lines and round-trips.
            sub_has_renderable = (
                has_renderable_attr
                or iface.dot1q_vlan is not None
            )
            if iface.description:
                out.append(
                    f"set interfaces {parent} unit {unit_num} "
                    f"description {_quote_always(iface.description)}"
                )
            if not iface.enabled:
                out.append(
                    f"set interfaces {parent} unit {unit_num} disable"
                )
            # GAP 7: per-unit 802.1Q tag on the routed sub-interface.
            if iface.dot1q_vlan is not None:
                _emit_unit_tags(out, parent, unit_num, iface, tagging)
            # A unit has no ``mtu`` of its own in Junos: it is set per
            # family (``family inet mtu``), and written for each family
            # the unit has.
            _emit_unit_mtu(
                out, parent, unit_num, iface, mtu_of.get(parent),
                media_mtu.get(parent),
            )
            # Sub-finding 9b: DHCP client.  Junos models the DHCP
            # client as a property of ``family inet`` (replacing the
            # ``address`` clause).  Emit the family inet dhcp form
            # only when no static IPv4 address is also configured —
            # Junos rejects ``family inet dhcp`` alongside a static
            # ``address`` line at commit time.
            if iface.dhcp_client and not iface.ipv4_addresses:
                out.append(
                    f"set interfaces {parent} unit {unit_num} "
                    f"family inet dhcp"
                )
            elif iface.dhcp_client:
                out.append("# review: " + review(
                    client_beside_an_address("family inet dhcp"),
                    f"interface {name}",
                ))
            placed = _vrrp_placement(
                iface.ipv4_addresses, iface.vrrp_groups,
            )
            for addr, groups in zip(iface.ipv4_addresses, placed, strict=True):
                out.append(_address_line(
                    f"set interfaces {parent} unit {unit_num}", "inet", addr,
                ))
                # The VRRP groups this address is the anchor of
                # (``_vrrp_placement``), right after it.
                _emit_vrrp_groups_for_address(
                    out, parent, unit_num, addr, groups, version_3,
                )
            out.extend(_primary_line(
                f"set interfaces {parent} unit {unit_num}", iface.ipv4_addresses,
            ))
            # GAP-EVPN-3: IPv6 addresses on sub-interfaces.
            # Junos emits scope-uniformly under family inet6 —
            # the canonical scope discriminator is informational
            # only on this codec.
            placed6, unplaced6 = _vrrp6_placement(
                iface.ipv6_addresses, iface.vrrp_groups,
            )
            for v6, groups6 in zip(iface.ipv6_addresses, placed6, strict=True):
                out.append(_address_line(
                    f"set interfaces {parent} unit {unit_num}", "inet6", v6,
                ))
                _emit_vrrp6_groups_for_address(
                    out, parent, unit_num, v6, groups6,
                )
            _say_vrrp6_unplaced(out, parent, unit_num, unplaced6)
            _say_fhrp_left_out(out, parent, unit_num, iface)
            _say_vrrp_version(out, parent, unit_num, iface, version_3)
            # The MACs of the unit's gateways.
            out.extend(_gateway_mac_lines(
                f"set interfaces {parent} unit {unit_num}",
                iface.ipv4_addresses, iface.ipv6_addresses,
                tree.anycast_gateway_mac, _vlan_of(name), in_a_vni,
            ))
            out.extend(_ipv6_client_lines(parent, unit_num, iface))
            out.extend(_tunnel_end_lines(parent, unit_num, iface))
            if not sub_has_renderable:
                if iface_is_vrf_bound.get(name, False):
                    out.append(
                        f"# set interfaces {parent} unit {unit_num} -- "
                        f"bare stub kept; required by routing-instance "
                        f"binding below"
                    )
                out.append(
                    f"set interfaces {parent} unit {unit_num}"
                )
            continue
        # Regular (unit-0 or non-unitised) interface.
        if emit_description:
            out.append(
                f"set interfaces {name} description "
                f"{_quote_always(iface.description)}"
            )
        if emit_disable:
            out.append(f"set interfaces {name} disable")
        if emit_mtu:
            out.append(f"set interfaces {name} mtu {media_mtu[name]}")
        # A member link of a bundle: no unit, and its bundle
        # (``set interfaces <member> ether-options 802.3ad ae<N>``).
        # Map the canonical LAG name (Cisco/Arista ``Port-Channel10``,
        # Aruba ``Trk1``, MikroTik ``bond1``) to its ``ae<N>``.
        if iface.lag_member_of:
            ae_name = lag_ae_by_canonical_name[iface.lag_member_of]
            alone = _what_a_member_states_alone(
                iface, bundle_layer2.get(iface.lag_member_of),
            )
            if alone:
                out.append("# review: " + review(
                    f"{name} is a member link of {ae_name}, and Junos takes "
                    f"no logical unit on a member link; not written: "
                    f"{', '.join(alone)}"
                ))
            out.append(
                f"set interfaces {name} ether-options 802.3ad {ae_name}"
            )
            continue
        # The tags of the device's unit 0 (``unit 0 vlan-id N``), which
        # the tree keeps on the device's own record.
        if iface.dot1q_vlan is not None:
            _emit_unit_tags(out, name, 0, iface, tagging)
        # The IP MTUs, where they are not the payload: ``family inet
        # mtu`` and ``family inet6 mtu`` on unit 0.
        _emit_unit_mtu(out, name, 0, iface, iface.mtu, media_mtu.get(name))
        # Sub-finding 9b: DHCP client.  Junos models the DHCP client
        # as ``family inet dhcp`` on ``unit 0``, replacing the static
        # ``address`` clause.  Emit only when no static IPv4 address
        # is configured — Junos rejects ``family inet dhcp`` alongside
        # a static ``address`` line at commit time.  Cisco IOS-XE
        # ``ip address dhcp`` and MikroTik DHCP-client interfaces
        # canonicalise to ``iface.dhcp_client=True`` and reach this
        # path on render-into-Junos cross-vendor flows.
        if iface.dhcp_client and not iface.ipv4_addresses:
            out.append(
                f"set interfaces {name} unit 0 family inet dhcp"
            )
        elif iface.dhcp_client:
            out.append("# review: " + review(
                client_beside_an_address("family inet dhcp"),
                f"interface {name}",
            ))
        # IPv4 addresses — emit under unit 0 (v1's convention).
        placed = _vrrp_placement(iface.ipv4_addresses, iface.vrrp_groups)
        for addr, groups in zip(iface.ipv4_addresses, placed, strict=True):
            out.append(_address_line(f"set interfaces {name} unit 0", "inet", addr))
            # The VRRP groups this address is the anchor of.
            _emit_vrrp_groups_for_address(
                out, name, 0, addr, groups, version_3,
            )
        out.extend(_primary_line(f"set interfaces {name} unit 0", iface.ipv4_addresses))
        # GAP-EVPN-3: IPv6 addresses also emit under unit 0.
        placed6, unplaced6 = _vrrp6_placement(
            iface.ipv6_addresses, iface.vrrp_groups,
        )
        for v6, groups6 in zip(iface.ipv6_addresses, placed6, strict=True):
            out.append(_address_line(f"set interfaces {name} unit 0", "inet6", v6))
            # The IPv6 groups this address is the anchor of.
            _emit_vrrp6_groups_for_address(out, name, 0, v6, groups6)
        _say_vrrp6_unplaced(out, name, 0, unplaced6)
        _say_fhrp_left_out(out, name, 0, iface)
        _say_vrrp_version(out, name, 0, iface, version_3)
        # The MACs of the gateways on the device's unit 0.
        out.extend(_gateway_mac_lines(
            f"set interfaces {name} unit 0",
            iface.ipv4_addresses, iface.ipv6_addresses,
            tree.anycast_gateway_mac, _vlan_of(name), in_a_vni,
        ))
        out.extend(_ipv6_client_lines(name, 0, iface))
        out.extend(_tunnel_end_lines(name, 0, iface))

        # --- L2 switchport emission (Phase 4 rank-4) ---
        #
        # Emitted after IP addresses so the L2 lines follow the L3
        # lines in deterministic order.  A bundle whose own record
        # states no Layer 2 is written with what its members state
        # alike (``lent_to_record``).
        layer2 = _layer2_lines(
            name, lent_to_record.get(name, iface), vlan_name_by_id,
        )
        out.extend(layer2)
        emitted_l2 = bool(layer2)

        # Empty-stub handling: the parse side creates an interface
        # entry for every ``set interfaces <name> ...`` line, even
        # when the trailing tokens land entirely in unmodelled
        # (Tier-3) grammar like ``unit 0 family ethernet-switching
        # ...``.  Or: the interface IS range-collapsed with no
        # per-interface specifics (no IP) — still need a placeholder
        # so round-trip keeps the interface in the canonical tree
        # even when the range block alone carries all its
        # attributes.
        #
        # When the canonical record is fully empty (no body, not in
        # an interface-range, no L2 / LAG): emit the bare line ONLY
        # when (a) a routing-instance binding requires it, OR (b)
        # this name is the parent of a sub-unit (``irb`` is parent
        # of ``irb.100``; reparse round-trip needs the parent
        # canonical to come back).  Otherwise skip entirely.
        # Cross-vendor renders into Junos used to leak ``set
        # interfaces irb.1`` and ``set interfaces ge-0/0/0`` stubs
        # from Cisco-source canonical trees where a Vlan or a
        # ``vrf forwarding Mgmt-vrf`` binding produced an interface
        # record with no other state.  Issue #9 in
        # tests/fixtures/real/user_smoke_findings.md.
        if (
            not has_renderable_attr
            and not is_range_member
            and not emitted_l2
        ):
            if iface_is_vrf_bound.get(name, False):
                # VRF-bound stub — keep the bare line so Junos's
                # commit-time validator finds the interface, with
                # an explanatory comment so operators don't wonder
                # why it's bodyless.
                out.append(
                    f"# set interfaces {name} -- bare stub kept; "
                    f"required by routing-instance binding below"
                )
                out.append(f"set interfaces {name}")
            elif name in iface_has_subunits:
                # Parent of one or more sub-units — round-trip
                # stability needs the bare line.
                out.append(f"set interfaces {name}")
            elif _IS_JUNOS_PHYSICAL_PORT_RE.match(name):
                # Junos-shaped physical port name (``ge-0/0/0``,
                # ``xe-1/0/24``, ``et-0/0/0``, ``mge-0/0/0``,
                # ``fxp0``, ``me0``, ``lo0``).  Junos parse creates
                # canonical entries for unmodelled (Tier-3) L2
                # grammar like the older ``unit 0 family ethernet-
                # switching port-mode trunk`` form (ksator EX4550
                # fixture, GAP 3 origin).  For round-trip stability
                # on Junos source, keep the bare line so reparse
                # restores the iface canonical.  Sub-interfaces
                # (``irb.1``, ``ge-0/0/0.100``) and non-Junos names
                # (``Vlan1``, ``Ethernet1/1``) deliberately don't
                # match — they're either logical-only or come from
                # a cross-vendor rename and the leak fix wins.
                out.append(f"set interfaces {name}")
            # else: fully empty, no reference, no children — skip.

    # --- aggregated-ether (LAG) stanzas (Phase 4 rank-4) ---
    #
    # Junos requires:
    #   * ``set chassis aggregated-devices ethernet device-count <N>``
    #     once at the chassis level — N must be at least the highest
    #     ae<id> in use; we use the highest number given, plus one.
    #   * ``set interfaces ae<N> aggregated-ether-options lacp <mode>``
    #     per LAG.  Member binding lives on the child via
    #     ``ether-options 802.3ad ae<N>`` (emitted inside the iface
    #     loop above).
    bundles_at = len(out)
    if tree.lags:
        device_count = max(ae_numbers.values()) + 1
        out.append(
            f"set chassis aggregated-devices ethernet device-count "
            f"{device_count}"
        )
        for lag in tree.lags:
            ae_name = lag_ae_by_canonical_name.get(lag.name)
            if ae_name is None:
                # Shouldn't happen — every CanonicalLAG was assigned
                # an ae-name in the lookup pass — but guard anyway.
                continue
            mode = lag_mode_by_canonical_name.get(lag.name, "active")
            # Junos LACP modes: ``active`` | ``passive``.  Static
            # (non-LACP) bundles emit no ``lacp`` line at all.
            if mode in ("active", "passive"):
                out.append(
                    f"set interfaces {ae_name} aggregated-ether-options "
                    f"lacp {mode}"
                )
            elif mode == ACTIVE_BACKUP:
                # Junos has no active-backup bond: a static ``ae``
                # (netcanon.migration._bonds).
                out.append(f"# {active_backup_review(ae_name)}")
    # A bundle with no record of its own, written with what its
    # members state alike: its unit, where the members' lines are not.
    for bundle, (record, member) in lent.items():
        if record is None:
            out.extend(_layer2_lines(
                lag_ae_by_canonical_name[bundle], member, vlan_name_by_id,
            ))

    # --- the VRRP version of every group (:func:`_vrrp_version_3`) ---
    if version_3:
        out.append("set protocols vrrp version-3")

    # --- vlans + VLAN-to-VNI mappings (GAP 6) ---
    # Pre-index VXLAN VNIs by vlan_id for matched emission.
    vni_by_vlan, said = _vnis_by_vlan(tree)
    out.extend(said)
    # Pre-index irb.<vid> interfaces so SVI emission can defer to
    # an explicit ``irb.<vid>`` CanonicalInterface when one is
    # already in the tree (preserves identity for round-trip on
    # fixtures that carry the irb stanzas as interfaces, e.g.
    # the Batfish ``junos2541`` EVPN-Type-5 capture).  A unit of the
    # older grammar's ``vlan`` device is one too, under its own name.
    routed_units: dict[int, str] = {}
    for _i in tree.interfaces:
        device, _, unit_number = _i.name.partition(".")
        if device in ("irb", "vlan"):
            try:
                vid = int(unit_number)
            except ValueError:
                continue
            if device == "irb" or vid not in routed_units:
                routed_units[vid] = _i.name
    # A VLAN whose interface has a name Junos does not read as one: its
    # addresses are written there, once.
    elsewhere = vlan_interfaces_by_another_name(tree, routed_units)
    out.extend(vlans_named_otherwise)
    for vlan in tree.vlans:
        vlan_key = vlan_name_by_id[vlan.id]
        out.append(
            f"set vlans {_quote_if_needed(vlan_key)} vlan-id {vlan.id}"
        )
        # A label moved into the name (``_vlan_labels``) has left an
        # empty description, so nothing is written twice.
        if vlan.description:
            out.append(
                f"set vlans {_quote_if_needed(vlan_key)} description "
                f"{_quote_always(vlan.description)}"
            )
        if vlan.id in vni_by_vlan:
            out.append(
                f"set vlans {_quote_if_needed(vlan_key)} vxlan vni "
                f"{vni_by_vlan[vlan.id]}"
            )
        # --- SVI L3 emission (Phase 4 rank-4) ---
        #
        # When a CanonicalVlan carries IPv4 addresses AND no
        # explicit irb.<vid> CanonicalInterface exists in the tree,
        # synthesise the SVI via Junos's ``irb`` (Integrated
        # Routing and Bridging) interface plus the
        # ``set vlans <NAME> l3-interface irb.<vid>`` binding.  When
        # an explicit irb.<vid> iface IS present, the iface loop
        # already emitted its ``family inet address`` lines — only
        # emit the l3-interface binding here.
        if vlan.id in elsewhere:
            out.append("# review: " + review(a_vlan_interface_elsewhere(
                vlan.id, elsewhere[vlan.id], f"irb.{vlan.id}", "Junos",
            )))
        elif vlan.ipv4_addresses and vlan.id not in routed_units:
            unit = f"set interfaces irb unit {vlan.id}"
            out.extend(
                _address_line(unit, "inet", addr) for addr in vlan.ipv4_addresses
            )
            out.extend(_primary_line(unit, vlan.ipv4_addresses))
            # The MACs of its gateways.  CanonicalVlan only carries
            # IPv4 (IPv6 SVI addresses live on the explicit irb.<vid>
            # CanonicalInterface, which the iface-emit loop handles).
            out.extend(_gateway_mac_lines(
                unit, vlan.ipv4_addresses, [], tree.anycast_gateway_mac,
                vlan.id, in_a_vni,
            ))
            # The VLAN is the unit's by its ``l3-interface`` line.  No
            # ``vlan-id`` on the unit: Juniper's pages on IRB interfaces
            # state none, and no configuration of the platform read here
            # has one.
            out.append(
                f"set vlans {_quote_if_needed(vlan_key)} l3-interface "
                f"irb.{vlan.id}"
            )
        elif vlan.id in routed_units:
            # Explicit irb.<vid> iface present — just emit the
            # l3-interface binding so reparse can re-attach it.
            out.append(
                f"set vlans {_quote_if_needed(vlan_key)} l3-interface "
                f"{routed_units[vlan.id]}"
            )

    # GAP-EVPN-2: emit ``set switch-options vtep-source-interface ...``
    # + ``set switch-options vxlan-port ...`` once per switch.  These
    # are switch-level on Junos; pull from the first CanonicalVxlan
    # record carrying a non-empty / non-default value.  Skip when no
    # VXLAN records exist (no-op for non-VXLAN configs).
    if tree.vxlan_vnis:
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
        if src_iface:
            # The statement takes a logical interface: Juniper's
            # reference says it is "usually the name of a logical
            # interface configured on the loopback interface", and
            # every Juniper EVPN-VXLAN example names ``lo0.0``.  Up to
            # 0.8.2 the device (``lo0``) was written.
            out.append(
                "set switch-options vtep-source-interface "
                f"{logical_unit(src_iface)}"
            )
        else:
            # A source no record names is not invented, and the line
            # says so where it would go (up to 0.8.2 nothing did).
            out.append(no_vtep_source(
                "", "set switch-options vtep-source-interface",
                vtep_source_address_of(tree.vxlan_vnis), comment="#",
            ))
        if udp_port != 4789:
            out.append(f"set switch-options vxlan-port {udp_port}")

    # --- routing-instances (GAP 6) ---
    # Build a map from vrf_name to interfaces that belong there
    # so we can emit ``set routing-instances <name> interface
    # <iface>`` lines.  Empty ``iface.vrf`` = global VRF, skip.
    # A VRF that is used and declared by no record is an instance
    # too (:func:`_instances`), and one of another platform with no
    # MPLS or EVPN statement a ``virtual-router``
    # (:func:`_instance_type`).
    ifaces_by_vrf: dict[str, list[str]] = {}
    managed: set[str] = set()
    for iface in tree.interfaces:
        if _bound_to_an_instance(iface, as_the_source):
            ifaces_by_vrf.setdefault(iface.vrf, []).append(iface.name)
            # Two records of one interface are one line.
            if not as_the_source and iface.name not in managed:
                managed.add(iface.name)
                said = _MANAGEMENT_VRFS.says(iface)
                # The lines stand together ahead of the instances, so each
                # names its interface.
                out.extend([f"# interface {iface.name} -- review: {said}"] if said else [])
        elif iface.vrf and not as_the_source:
            out.append("# review: " + review(
                f"interface {iface.name} is in VRF {iface.vrf} on the source, "
                "and Junos takes its management port in no routing instance but "
                "its own, mgmt_junos: the port is in the default instance here, "
                "and `set system management-instance` moves it to that one, "
                "where the routes of the VRF then have to be stated",
                f"interface {iface.name}",
            ))
    for ri in _instances(tree, as_the_source):
        instance_type = _instance_type(ri, as_the_source)
        # Junos makes the management port's instance itself, and the
        # tree's ``vrf`` is no type the config stated for it.
        if not (
            ri.name == MANAGEMENT_INSTANCE and instance_type == "vrf" and not _is_in_a_vpn(ri)
        ):
            out.append(
                f"set routing-instances {_quote_if_needed(ri.name)} "
                f"instance-type {instance_type}"
            )
        if instance_type == "vrf" and not as_the_source:
            out.extend(_what_a_vrf_lacks(ri))
        if ri.description:
            out.append(
                f"set routing-instances {_quote_if_needed(ri.name)} "
                f"description {_quote_always(ri.description)}"
            )
        if ri.route_distinguisher:
            # (#482) Junos `route-distinguisher` accepts exactly
            # as-number:number / number:id / ip-address:id.  `auto` is
            # not among them, so a source that wrote `rd auto` (NX-OS,
            # AOS-CX) must not have the keyword copied into this slot --
            # and unlike vrf-target below, Junos offers no native
            # derive-it-yourself form here to fall back on.
            if is_derivation_keyword(ri.route_distinguisher):
                out.append(
                    "# " + derived_review_comment(
                        "route-distinguisher", "Junos",
                        where=f"routing-instances {ri.name}",
                    )
                )
            else:
                out.append(
                    f"set routing-instances {_quote_if_needed(ri.name)} "
                    f"route-distinguisher {ri.route_distinguisher}"
                )
        out.extend(_vrf_target_lines(ri))
        # Interface bindings: Junos routing-instances always
        # reference a UNIT (:func:`.port_names.logical_unit`).
        for iface_name in ifaces_by_vrf.get(ri.name, []):
            out.append(
                f"set routing-instances {_quote_if_needed(ri.name)} "
                f"interface {logical_unit(iface_name)}"
            )
        # Type-5 L3 VNI.
        if ri.l3_vni is not None:
            out.append(
                f"set routing-instances {_quote_if_needed(ri.name)} "
                f"protocols evpn ip-prefix-routes vni {ri.l3_vni}"
            )

    # --- routing-options ---
    # An IPv6 route is a route of ``inet6.0``: "set routing-options
    # rib inet6.0 static route ::/0 next-hop ..." (Juniper, Example:
    # Configuring IPv6 Static Routes), and of ``<instance>.inet6.0``
    # in a routing instance ("In a routing instance, the routing
    # table name must include the routing instance name", rib
    # (Routing Options)).  Up to 0.7.7 it was written under
    # ``routing-options static``, as an IPv4 route is.
    # A route's distance is its preference: the next hops of a
    # destination at its first distance are its ``next-hop``s, under
    # the route's ``preference``, and each other one is a
    # ``qualified-next-hop`` at a preference of its own (Juniper,
    # static (Routing Options)), as a floating static route is
    # written on Junos.
    out.extend(_static_route_lines(tree.static_routes))

    # --- snmp ---
    if tree.snmp is not None:
        # A community's list is a ``clients`` entry for each network,
        # closed by ``default restrict`` -- "deny access to all SNMP
        # clients for which access is not granted" (Juniper, SNMP
        # Communities) -- which is also its form for a list of none.  A
        # list this codec does not write never reaches here
        # (``JunosCodec.writes_snmp_clients_of``).
        for c in tree.snmp.communities:
            access = "read-write" if c.read_write else "read-only"
            name = _quote_if_needed(c.community)
            out.append(f"set snmp community {name} authorization {access}")
            if c.clients is not None:
                out.extend(f"set snmp community {name} clients {n}" for n in c.clients)
                out.append(f"set snmp community {name} clients default restrict")
        if tree.snmp.location:
            out.append(
                f"set snmp location {_quote_always(tree.snmp.location)}"
            )
        if tree.snmp.contact:
            out.append(
                f"set snmp contact {_quote_always(tree.snmp.contact)}"
            )
        # A trap group's NAME is the community its v1 / v2c traps are
        # sent with (Juniper, "SNMP Traps").  Up to 0.7.7 every host
        # went into a group called `targets`, a community nobody
        # wrote.  A host goes into the group named by its own community
        # (or the tree's first, where the source names none for it), so
        # that hosts sent different communities are in groups of their
        # own; where the tree holds none, the host is a comment line
        # (`no_trap_community`).
        #
        # A host sent SNMPv3 notifications is not put in a trap group,
        # whose name is a v1 / v2c community: it is written after the
        # users, where it is known which users the output writes
        # (`_v3_trap_host_lines`), and its comment line, where it has
        # one, stands here, in its slot of the hosts' lines.
        hosts_at = len(out)
        host_lines: list[str] = []
        v3_hosts: list[Any] = []
        v3_slots: list[int] = []
        for host in tree.snmp.trap_hosts:
            if host.v3_user:
                v3_slots.append(len(host_lines))
                v3_hosts.append(host)
                host_lines.append("")
                continue
            # A trap group sends its targets traps; Junos sends an
            # inform only through SNMPv3 (`inform_host_why`).
            if host.notification == "inform":
                host_lines.append(inform_host_not_written(
                    "#",
                    f"set snmp trap-group <community> targets {host.address}",
                    "Junos",
                ))
                continue
            community = tree.snmp.community_of(host)
            if not community:
                host_lines.append(no_trap_community(
                    "#",
                    f"set snmp trap-group <community> targets {host.address}",
                ))
                continue
            host_lines.append(
                f"set snmp trap-group "
                f"{_quote_if_needed(community)} targets {host.address}"
            )
        # SNMPv3 users — emit USM (auth / priv keys) lines then
        # VACM (group binding), each protocol from :data:`_SNMPV3_AUTH`
        # and :data:`_SNMPV3_PRIV`.  A user with neither is written
        # ``authentication-none``, and its VACM binding.  A protocol Junos has not is a
        # review line in place of the user: AES-192 was once written as
        # a statement Junos does not have (``privacy-aes192``), and a
        # protocol no table held would have left that half out, writing
        # the user with no authentication or no privacy at all.
        #
        # Each user written, to its group: a trap host is sent SNMPv3
        # notifications as one of these, or is a comment line.
        users_written: dict[str, str] = {}
        # Each user written, for the groups declared after them.
        written: list = []
        # From Junos, a user whose group's grant the tree does not state
        # is in a group that grants it nothing to read, or in none, as
        # here (:func:`.._helpers.v3_group_not_declared`).
        as_the_source = tree.source_vendor == "juniper_junos"
        # What is declared, for each user to be checked against.
        declared = v3_groups_declared(tree.snmp.v3_users)
        for u in tree.snmp.v3_users:
            # ⚠️ ``authentication-key`` is the PROCESSED form -- the value
            # Junos stores for a key of its own.  Another agent's key written
            # there commits cleanly and authenticates nobody, and a genuine
            # passphrase written there is stored as though it were already a
            # key.  Junos has the portable leaf for that half:
            # ``authentication-password``, from which it derives the key
            # itself.  So a passphrase is routed through the password leaf, a
            # key bound to the source device is refused outright (taking its
            # VACM binding with it -- a security-name with no usable key
            # authenticates nobody), and Junos's own value goes back verbatim.
            # Policy: :mod:`netcanon.migration._usm_keys`.
            if refuses_snmpv3_user(u, tree.source_vendor):
                kind = user_usm_kind(u, tree.source_vendor)
                out.append(
                    f"# snmpv3 user {u.name} -- review: a {kind} USM key "
                    f"belongs to the source agent, so Junos cannot re-use "
                    f"it; re-create this user and re-key it on the target"
                )
                continue
            # A privacy key that names no cipher is said in place of
            # the user: written with another cipher, or with none, it
            # is not the user the source holds.
            said = unstated_cipher(u, tree.source_vendor, "juniper_junos")
            if said:
                out.append("# " + said)
                continue
            lacked = protocols_lacked(u, _SNMPV3_AUTH, _SNMPV3_PRIV)
            if lacked:
                out.append("# " + review_line(
                    f"snmpv3 user {u.name}",
                    f"Junos has no {' and no '.join(lacked)}, and a user "
                    f"written with another would not match its manager; "
                    f"re-create this user on the target",
                ))
                continue
            # AES-256 with a hash too short for the key: how Junos extends
            # it is not established, so a source that names its method is
            # written with a line that asks for a check.
            fit = aes_key_fit(u, tree.source_vendor, "juniper_junos", "Junos")
            if fit.refused:
                out.append("# " + fit.refused)
                continue
            if fit.doubted:
                out.append("# " + fit.doubted)
            # The two keys land on two independent ``set`` lines, so each
            # picks its own leaf.
            auth_leaf = (
                "authentication-password"
                if classify_usm_key(
                    u.auth_passphrase, tree.source_vendor, u.auth_kind,
                ) == PLAINTEXT
                else "authentication-key"
            )
            priv_leaf = (
                "privacy-password"
                if classify_usm_key(
                    u.priv_passphrase, tree.source_vendor, u.priv_kind,
                ) == PLAINTEXT
                else "privacy-key"
            )
            if u.auth_protocol:
                auth_cmd = _SNMPV3_AUTH[u.auth_protocol.lower()]
                out.append(
                    f"set snmp v3 usm local-engine user "
                    f"{_quote_if_needed(u.name)} {auth_cmd} "
                    f"{auth_leaf} "
                    f"{_quote_always(u.auth_passphrase)}"
                )
            if u.priv_protocol:
                priv_cmd = _SNMPV3_PRIV[fit.protocol]
                out.append(
                    f"set snmp v3 usm local-engine user "
                    f"{_quote_if_needed(u.name)} {priv_cmd} "
                    f"{priv_leaf} "
                    f"{_quote_always(u.priv_passphrase)}"
                )
            if not u.auth_protocol and not u.priv_protocol:
                # A user with no keys (noAuthNoPriv) is a USM user all
                # the same: written with its VACM binding alone, it was
                # a security name no USM entry has.
                out.append(
                    f"set snmp v3 usm local-engine user "
                    f"{_quote_if_needed(u.name)} authentication-none"
                )
            # The group is declared after the users where the tree
            # states what it grants; where it does not, the user is in a
            # group this output does not declare, or in none, and a line
            # says so.
            if u.group:
                undeclared = v3_group_not_declared(
                    u, u.group, "Junos", as_the_source=as_the_source,
                    declared=declared,
                )
                if undeclared:
                    out.append("# " + undeclared)
                out.append(
                    f"set snmp v3 vacm security-to-group "
                    f"security-model usm security-name "
                    f"{_quote_if_needed(u.name)} group "
                    f"{_quote_if_needed(u.group)}"
                )
            elif not as_the_source and u.group_access != V3_NO_ACCESS:
                # A user in no group meets no entry, and is refused
                # every object, as one whose group grants it none is.
                out.append("# " + review_line(
                    f"snmpv3 user {u.name}",
                    "the source states no group for it, and this output "
                    "puts it in none (no vacm security-to-group line); put "
                    "it in a group on Junos with what the user may read",
                ))
            users_written[u.name] = u.group
            written.append(u)
        out.extend(v3_group_lines(
            v3_groups_declared(written, beside=tree.snmp.v3_users), _quote_if_needed,
        ))
        said, in_force = _v3_trap_host_lines(v3_hosts, users_written)
        for slot, line in zip(v3_slots, said, strict=True):
            host_lines[slot] = line
        out[hosts_at:hosts_at] = [line for line in host_lines if line]
        out.extend(in_force)

    # --- DHCP server pools (Cluster E.1-B) ---
    #
    # The stack-based grammar (``access address-assignment pool`` and
    # a ``dhcp-local-server`` group), from :mod:`.dhcp_pools`, which
    # also says what a pool with no whole range is written as.  The
    # legacy ``system services dhcp pool`` form (deprecated on M / MX /
    # SRX from ~2010) is read by the parser and never written.
    if tree.dhcp_servers:
        out.extend(_dhcp_pools(tree)[0])

    # --- apply-groups / group-content (GAP 9b) ---
    # Emit the full `set groups <G> <body...>` blocks for
    # operator round-trip fidelity, followed by the matching
    # `set apply-groups <G>` statements.  Each group body
    # contains the exact tokens we captured on parse, preserving
    # operator-authored structure.  This produces RE-PARSED
    # canonical trees identical to the ORIGINAL parse (thanks
    # to idempotent list _apply_* functions) AND makes the
    # rendered output look like hand-written Junos again.
    # But for a line that applies a group below the top which this
    # output does not define: its body was not kept, and the job
    # names the level it was applied at.
    # Nor a line of a DHCP pool that is written above, outside the group
    # (:mod:`.pools_in_groups`).
    settled = settle(tree, _dhcp_pool_name)
    bodies = settled.bodies
    if settled.lost:
        out.append("# review: " + review(settled.said()))
    if bodies:
        without_groups(bodies)
        for gname in tree.apply_groups:
            for tokens in bodies.get(gname, ()):
                # Re-quote tokens containing whitespace or shell-
                # special chars so the re-parser (shell-word rules)
                # re-tokenises to the same token list.
                quoted = " ".join(
                    _quote_if_needed(t) for t in tokens
                )
                out.append(
                    f"set groups {_quote_if_needed(gname)} "
                    f"{quoted}"
                )
    for gname in tree.apply_groups:
        # Never a group the output does not define: ``apply-groups``
        # beside no body applies nothing, or names a group of the
        # source's own (``${node}``) that the target is not given.
        if bodies.get(gname):
            out.append(f"set apply-groups {_quote_if_needed(gname)}")

    # A bundle whose name is not its ``ae<N>``, where a line written
    # above has it by that name.  Asked of the lines, so that a name
    # nothing in the output refers to is not said.
    out[bundles_at:bundles_at] = [
        "# review: " + review(
            f"the LAG {bundle} is written as {ae_name}, and other lines of "
            f"this output {'may ' if len(bundle.split()) > _WORDS_LOOKED_FOR else ''}"
            f"have it as {bundle}, which is no bundle on Junos: "
            f"an entry in the port map from the name the LAG has in the "
            f"source to {ae_name} moves them"
        )
        for bundle, ae_name in _bundles_by_another_name(out, lag_ae_by_canonical_name)
    ]

    result = "\n".join(out)
    if result:
        result += "\n"

    logger.debug(
        "juniper_junos rendered: hostname=%r ifaces=%d vlans=%d "
        "routes=%d users=%d snmp=%s (output=%d chars)",
        tree.hostname,
        len(tree.interfaces),
        len(tree.vlans),
        len(tree.static_routes),
        len(tree.local_users),
        "yes" if tree.snmp else "no",
        len(result),
    )
    return result


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


#: "supports only the em0 and fxp0 interfaces" (Juniper, *Management
#: Interface in a Dedicated Instance*, on ``mgmt_junos``; read as a search
#: excerpt).
_MANAGEMENT_VRFS = ManagementVrfs(
    "Junos", is_in_the_management_instance,
    closed={MANAGEMENT_INSTANCE: "by Juniper's guide"},
)


def _bound_to_an_instance(iface: CanonicalInterface, as_the_source: bool) -> bool:
    """Whether *iface* is written as an interface of its VRF's
    instance: one in no VRF is not, nor a management port of another
    platform's VRF (:func:`.port_names.is_in_the_management_instance`),
    nor one of a Junos config that is in its own by a statement of the
    system (:mod:`.management_instance`).
    """
    if as_the_source:
        return bool(iface.vrf) and not is_put_there_by_the_statement(iface)
    return bool(iface.vrf) and not is_in_the_management_instance(iface.name)


def _instances(
    tree: CanonicalIntent, as_the_source: bool,
) -> list[CanonicalRoutingInstance]:
    """The routing instances to write: the ones *tree* declares, then
    one for each VRF that is only used.

    An interface names its VRF on every other platform (``vrf
    forwarding <name>``); on Junos the instance names the interface.
    A VRF no record declares -- a part of a config has the interface
    and not the definition -- would have no line of its own, and the
    interface would be in the global table with its addresses.  Up
    to 0.8.2 it was, and nothing said so.

    A static route's VRF is counted as an interface's is, but for a
    config of Junos: there the route's line names the instance
    already, and what the config does not say of it is not said.
    """
    declared = {ri.name for ri in tree.routing_instances}
    empty = set() if as_the_source else _left_empty_by_the_management_port(tree)
    used = dict.fromkeys(
        iface.vrf for iface in tree.interfaces
        if _bound_to_an_instance(iface, as_the_source)
    )
    if not as_the_source:
        used.update(dict.fromkeys(r.vrf for r in tree.static_routes if r.vrf))
    return [
        *(ri for ri in tree.routing_instances if ri.name not in empty),
        *(
            CanonicalRoutingInstance(name=name)
            for name in used if name not in declared
        ),
    ]


def _left_empty_by_the_management_port(tree: CanonicalIntent) -> set[str]:
    """The VRFs of another platform whose instance would hold nothing: the
    management port is all there is in each, and Junos takes that port in
    no instance an operator writes (:func:`_bound_to_an_instance`)."""
    ports = {i.vrf for i in tree.interfaces if i.vrf and is_in_the_management_instance(i.name)}
    if not ports:
        return ports
    held = {i.vrf for i in tree.interfaces if not is_in_the_management_instance(i.name)}
    held.update(r.vrf for r in tree.static_routes)
    held.update(r.vrf for r in tree.evpn_type5_routes)
    held.update(
        ri.name for ri in tree.routing_instances
        if ri.instance_type not in L3_INSTANCE_TYPES or ri.description
        or ri.route_distinguisher or ri.rt_imports or ri.rt_exports or ri.l3_vni is not None
    )
    return ports - held


def _instance_type(ri: CanonicalRoutingInstance, as_the_source: bool) -> str:
    """The ``instance-type`` of *ri*.

    A VRF of another platform is the tree's ``vrf`` whether or not it
    takes part in an MPLS or EVPN VPN.  On Junos the two are two
    types.  Of ``vrf`` Juniper says "You must configure the
    interface, route-distinguisher, vrf-import, and vrf-export
    statements for this type of routing instance", and of
    ``virtual-router``, "You do not need to configure the
    route-distinguisher, vrf-import, and vrf-export statements"
    (instance-type statement).  So a VRF with no route
    distinguisher, no route target and no VNI of its own is a
    ``virtual-router``.  Up to 0.8.2 it was written ``vrf``, which
    the page says a device does not take without them.

    A config of Junos (*as_the_source*) keeps the type it states.
    """
    if as_the_source or ri.instance_type != "vrf":
        return ri.instance_type
    return "vrf" if _is_in_a_vpn(ri) else "virtual-router"


def _is_in_a_vpn(ri: CanonicalRoutingInstance) -> bool:
    """Whether *ri* states anything of an MPLS or EVPN VPN."""
    return bool(
        ri.route_distinguisher or ri.rt_imports or ri.rt_exports
        or ri.l3_vni is not None
    )


def _what_a_vrf_lacks(ri: CanonicalRoutingInstance) -> list[str]:
    """A review line for each statement an ``instance-type vrf`` has
    to have (:func:`_instance_type`) and *ri* has no value for.

    ``vrf-target`` stands for the two policies: with it alone Junos
    makes them itself (Juniper, vrf-target statement).  A
    distinguisher or a target the source derives itself is a value
    here, and has its own line where Junos cannot derive it.
    """
    where = f"routing-instances {ri.name}"
    lines: list[str] = []
    if not ri.route_distinguisher:
        lines.append("# review: " + review(
            f"routing instance {ri.name} is of type vrf, for which Junos "
            "requires a route-distinguisher, and the source states none: "
            "set one", where,
        ))
    if not (ri.rt_imports or ri.rt_exports):
        lines.append("# review: " + review(
            f"routing instance {ri.name} is of type vrf, for which Junos "
            "requires a vrf-target or vrf-import and vrf-export "
            "policies, and the source states no route target: set one",
            where,
        ))
    return lines


def _vrf_target_lines(ri: CanonicalRoutingInstance) -> list[str]:
    """The ``vrf-target`` lines of *ri*.

    The statement has one community for both directions, or one for
    each (``import``, ``export``), where ``vrf-import`` takes a list of
    policies; a second line of a kind takes the place of the first.
    Up to 0.8.2 one was written for each target of a VRF that has
    several, and the device kept the last.  One is written now: a target
    the VRF both imports and exports, else its first; the others are
    said in a review line.  Policies are not made up for them.

    ``auto`` is an alternative to ``target:<community>`` and is written
    where both directions have it: Junos has none for one direction, and
    there a comment line says so (:func:`derived_review_comment`).
    """
    head = f"set routing-instances {_quote_if_needed(ri.name)} vrf-target"
    stated = {
        way: [rt for rt in targets if not is_derivation_keyword(rt)]
        for way, targets in (("import", ri.rt_imports), ("export", ri.rt_exports))
    }
    exported = set(stated["export"])
    shared = next((rt for rt in stated["import"] if rt in exported), None)
    one = {way: shared or next(iter(targets), None) for way, targets in stated.items()}
    imports, exports = (
        [rt for rt in targets if is_derivation_keyword(rt) or rt == one[way]]
        for way, targets in (("import", ri.rt_imports), ("export", ri.rt_exports))
    )
    lines: list[str] = []
    if imports == exports:
        for rt in imports:
            lines.append(f"{head} auto" if is_derivation_keyword(rt) else f"{head} target:{rt}")
    else:
        for way, targets in (("import", imports), ("export", exports)):
            for rt in targets:
                lines.append(
                    "# " + derived_review_comment(
                        f"route-target {way}", "Junos", where=f"routing-instances {ri.name}",
                    )
                    if is_derivation_keyword(rt) else f"{head} {way} target:{rt}"
                )
    left_out = [
        f"{way}s {a_few_named(others)}"
        for way, targets in stated.items()
        if (others := [rt for rt in targets if rt != one[way]])
    ]
    if left_out:
        lines.append("# review: " + review(
            f"routing instance {ri.name} also {' and '.join(left_out)}: a Junos "
            "vrf-target has one route target a direction, so they are not "
            "written: state every target of the instance in vrf-import and "
            "vrf-export policies, which Junos uses in place of vrf-target",
            f"routing-instances {ri.name}",
        ))
    return lines


def _static_route_lines(routes: list[CanonicalStaticRoute]) -> list[str]:
    """The ``routing-options`` lines of *routes*, in their order.

    The next hops of one destination (in one VRF) are one route.  Its
    preference is the distance of the next hops written ``next-hop``:
    none, where one of them states no distance (the tree's 0, which
    is Junos's own default), else the least.  A next hop at another
    distance is a ``qualified-next-hop <gw> preference <distance>``.
    A route out of an interface with no next hop is not written: Junos
    requires one.

    The route that discards (:attr:`CanonicalStaticRoute.discards`) is
    ``<destination> discard``, which drops what it matches and sends no
    ICMP unreachable (``reject`` sends one), under its distance as the
    route's ``preference``.  Juniper documents ``discard`` and
    ``next-hop`` as forms of a route, and no Juniper page we have read
    says whether one route takes both (not established), so a route
    that discards beside a next hop of its destination is not written,
    under a comment line; its
    validation path (``/routing/static-route/discard/beside-a-next-hop``)
    is unsupported and the job says so.  Up to 0.8.2 no route that
    discards was written.
    """
    primary: dict[tuple[str, str], int] = {}
    for route in routes:
        if route.gateway:
            key = (route.vrf, route.destination)
            metric = max(route.metric, 0)
            primary[key] = min(primary.get(key, metric), metric)
    lines: list[str] = []
    written: set[tuple[str, str]] = set()
    for route in routes:
        if not route.gateway and not route.discards:
            continue
        if ":" in route.destination:
            table = f"{route.vrf}.inet6.0" if route.vrf else "inet6.0"
            static = f"rib {_quote_if_needed(table)} static"
        else:
            static = "static"
        if route.vrf:
            # Per-VRF static routes nest under the routing-instance
            # (v0.2.0 — graduated /routing/static-route/vrf to
            # supported).  Junos accepts set-lines in any order, so
            # emitting here (rather than inside the routing-instances
            # block) round-trips cleanly.
            head = (
                f"set routing-instances {_quote_if_needed(route.vrf)} "
                f"routing-options {static} route {route.destination}"
            )
        else:
            head = f"set routing-options {static} route {route.destination}"
        key = (route.vrf, route.destination)
        metric = max(route.metric, 0)
        if route.discards:
            if key in primary:
                lines.append("# review: " + review(
                    f"static route {route.destination}"
                    + (f" in VRF {route.vrf}" if route.vrf else "")
                    + " discards beside a next hop of the same destination; "
                    "Juniper documents discard and next-hop as forms of a "
                    "route, and whether one route takes both is not "
                    "established, so the route that discards is not written"
                ))
            elif key not in written:
                written.add(key)
                lines.append(f"{head} discard")
                if metric:
                    lines.append(f"{head} preference {metric}")
            continue
        if metric == primary[key]:
            lines.append(f"{head} next-hop {route.gateway}")
        else:
            lines.append(
                f"{head} qualified-next-hop {route.gateway} preference {metric}"
            )
        if key not in written:
            written.add(key)
            if primary[key]:
                lines.append(f"{head} preference {primary[key]}")
    return lines


class _Placed(NamedTuple):
    """A VRRP group written under one address of its unit, and the
    virtual addresses of it that the address's subnet does not hold
    where the unit has another address the group could have been
    under (empty for a unit of one address: nothing was chosen)."""

    group: Any
    outside: list[str]


def _ipv4_int(text: str) -> int | None:
    """The address *text* as an integer, or ``None`` where it is
    not an IPv4 address."""
    try:
        return int(ipaddress.IPv4Address(text))
    except ValueError:
        return None


def _mask(length: int) -> int:
    """The IPv4 netmask of *length* bits, as an integer."""
    return (0xFFFFFFFF << (32 - length)) & 0xFFFFFFFF


def _vrrp_placement(
    addresses: list[Any], vrrp_groups: list[Any],
) -> list[list[_Placed]]:
    """The VRRP groups to write under each IPv4 address of a unit,
    one list for each address, in the order of *addresses*.

    Junos configures a ``vrrp-group`` under one ``family inet
    address`` (Juniper, "Configuring Basic VRRP Support": the
    hierarchy is ``[edit interfaces <name> unit <n> family inet
    address <address>]``), and the tree keeps a unit's groups beside
    its addresses, with nothing that says which address each was
    under.  Written under every address, each group was configured
    once for each address of its unit, a group of one subnet under
    an address of another included.  So each group is written once:
    under the first address whose subnet holds one of its virtual
    addresses, taken in the order the group states them, and else
    under the first address of the unit, the primary.  Where the
    unit has more than one address, a virtual address the chosen
    address's subnet does not hold is in ``_Placed.outside``, for a
    review line and a warning (:func:`vrrp_placement_warnings`).
    That Junos refuses such a group is not established: Juniper's
    page asks a virtual address to share the interface's subnet for
    an IPv6 link-local one only.

    A group with ``mode != "vrrp"`` (HSRP, CARP) is not written:
    Junos has no native HSRP or CARP.  A review line stands in its
    place (:func:`_say_fhrp_left_out`), and the capability matrix
    declares it (``_DROPPED`` in ``codec.py``).  A group's IPv6 virtual addresses are not written
    here: Junos states IPv6 VRRP as a ``vrrp-inet6-group`` under a
    ``family inet6`` address (:func:`_vrrp6_placement`), so a group
    with no IPv4 virtual address has no place under an IPv4 one.

    Each virtual address is looked up once for each prefix length
    the unit's addresses have (a key of the subnet, never a pass
    over the addresses), so a unit of many addresses and many
    groups costs their sum.
    """
    placed: list[list[_Placed]] = [[] for _ in addresses]
    if not addresses:
        return placed
    first_of: dict[tuple[int, int], int] = {}
    own: list[tuple[int, int] | None] = []
    for at, addr in enumerate(addresses):
        value = _ipv4_int(addr.ip)
        length = addr.prefix_length
        if value is None or not 0 <= length <= 32:
            own.append(None)
            continue
        key = (length, value & _mask(length))
        own.append(key)
        first_of.setdefault(key, at)
    lengths = sorted({key[0] for key in first_of})

    def holder(vip: int) -> int | None:
        found = [
            first_of[(length, vip & _mask(length))]
            for length in lengths
            if (length, vip & _mask(length)) in first_of
        ]
        return min(found) if found else None

    for group in vrrp_groups:
        if group.mode != "vrrp" or not group.virtual_ips:
            continue
        vips = [(vip, _ipv4_int(vip)) for vip in group.virtual_ips]
        at = next(
            (
                found for _, value in vips
                if value is not None
                and (found := holder(value)) is not None
            ),
            0,
        )
        outside: list[str] = []
        if len(addresses) > 1:
            key = own[at]
            outside = [
                vip for vip, value in vips
                if key is None or value is None
                or (key[0], value & _mask(key[0])) != key
            ]
        placed[at].append(_Placed(group, outside))
    return placed


def vrrp_placement_warnings(tree: CanonicalIntent) -> list[str]:
    """One warning for each review line the output has for a VRRP
    group: one written under an address of its unit whose subnet
    does not hold all its virtual addresses, where the unit has
    another (:func:`_vrrp_placement`)."""
    warnings: list[str] = []
    for iface in tree.interfaces:
        placed = _vrrp_placement(iface.ipv4_addresses, iface.vrrp_groups)
        for addr, groups in zip(iface.ipv4_addresses, placed, strict=True):
            for entry in groups:
                if not entry.outside:
                    continue
                warnings.append(
                    f"VRRP group {entry.group.group_id} of {iface.name} "
                    f"is written under address "
                    f"{addr.ip}/{addr.prefix_length}, whose subnet does "
                    f"not hold its virtual address "
                    f"{', '.join(entry.outside)}: Junos binds a group to "
                    f"one address; the output has a review line"
                )
    return warnings


def _emit_vrrp_groups_for_address(
    out: list[str],
    parent: str,
    unit_num: int,
    addr: Any,
    vrrp_groups: list[_Placed],
    version_3: bool = False,
) -> None:
    """Emit the Junos ``vrrp-group`` set-lines of the groups
    :func:`_vrrp_placement` put under the IPv4 address *addr*.

    Each line has the full ``set interfaces <parent> unit <N> family
    inet address <ip>/<prefix> vrrp-group <gid>`` path, so the
    address is the group's anchor.  A group written under an
    address whose subnet does not hold a virtual address of it is
    preceded by a review line that says so.

    *version_3* is whether the output states ``protocols vrrp
    version-3`` (:func:`_vrrp_version_3`).  Version 3 has no
    authentication (RFC 5798 took it out of the protocol), so on such a
    device a group's key is not written, and a review line says so:
    written, it would have read as a key in force.
    """
    if not vrrp_groups:
        return
    addr_str = f"{addr.ip}/{addr.prefix_length}"
    prefix = (
        f"set interfaces {parent} unit {unit_num} "
        f"family inet address {addr_str}"
    )
    for group, outside in vrrp_groups:
        if outside:
            out.append(
                f"# review: vrrp-group {group.group_id} of {parent} "
                f"unit {unit_num} is written under {addr_str}, whose "
                f"subnet does not hold its virtual address "
                f"{', '.join(outside)}; Junos binds a group to one "
                f"address -- not established that it commits here"
            )
        for vip in group.virtual_ips:
            out.append(
                f"{prefix} vrrp-group {group.group_id} "
                f"virtual-address {vip}"
            )
        if group.priority != 100:
            out.append(
                f"{prefix} vrrp-group {group.group_id} "
                f"priority {group.priority}"
            )
        if group.preempt:
            out.append(
                f"{prefix} vrrp-group {group.group_id} preempt"
            )
        else:
            out.append(
                f"{prefix} vrrp-group {group.group_id} no-preempt"
            )
        out.extend(_vrrp_interval_lines(
            f"{prefix} vrrp-group {group.group_id}", group, version_3,
            f"interfaces {parent} unit {unit_num}",
        ))
        out.extend(_track_lines(
            f"{prefix} vrrp-group {group.group_id}", group,
            f"interfaces {parent} unit {unit_num}",
        ))
        if version_3 and group.authentication:
            out.append("# review: " + review(
                f"vrrp-group {group.group_id} is written without its key: the "
                f"output states protocols vrrp version-3, and VRRP version 3 "
                f"has no authentication (RFC 5798)",
                f"interfaces {parent} unit {unit_num}",
            ))
            continue
        out.extend(_vrrp_key_lines(
            f"{prefix} vrrp-group {group.group_id}", group.authentication,
            f"interfaces {parent} unit {unit_num}, vrrp-group {group.group_id}",
        ))


#: The longest IPv4 advertisement interval Junos takes under VRRP
#: version 3, in whole seconds (Juniper's ``fast-interval``: 10 through
#: 40,950 milliseconds under version 3).
_LONGEST_FAST_INTERVAL = 40


def _vrrp_interval_lines(
    path: str, group: Any, version_3: bool, where: str,
) -> list[str]:
    """The advertisement interval of the IPv4 *group*, each line on the
    group's *path*.

    Juniper's "Configuring VRRP" (High Availability guide): once
    ``protocols vrrp version-3`` is set, ``advertise-interval`` cannot
    set the interval, and ``fast-interval`` does, in milliseconds (10
    through 40,950).  So on an output of version 3
    (:func:`_vrrp_version_3`) the interval is written as
    ``fast-interval``, and one longer than it takes is said in a review
    line that holds the job; on any other output it is
    ``advertise-interval``, in seconds.  The default (1) is not
    written.

    Args:
        path: ``set interfaces ... vrrp-group <gid>``.
        group: The group.
        version_3: Whether the output states ``protocols vrrp
            version-3``.
        where: The unit, for the review line.

    Returns:
        The lines; none for the default interval.
    """
    interval = group.advertisement_interval
    if interval in (0, 1):
        return []
    if not version_3:
        return [f"{path} advertise-interval {interval}"]
    if interval <= _LONGEST_FAST_INTERVAL:
        return [f"{path} fast-interval {interval * 1000}"]
    return ["# review: " + review(
        f"vrrp-group {group.group_id} is written without its advertisement "
        f"interval of {interval} seconds: the output states protocols vrrp "
        f"version-3, where Junos sets it with fast-interval, at most 40,950 "
        f"milliseconds",
        where,
    )]


#: The ``authentication-type`` of each scheme of a typed key, and the
#: longest key Juniper gives for it ("authentication-key (Protocols
#: VRRP)": "For simple authentication, from 1 through 8 characters
#: long.  For Message Digest 5 (MD5) authentication, from 1 through 16").
_VRRP_KEY_TYPES = {"plain": ("simple", 8), "md5": ("md5", 16)}


def _vrrp_key_lines(stem: str, authentication: str, where: str) -> list[str]:
    """The two statements of a group's key, or a comment that says why
    there is none and never what the key is.

    Args:
        stem: The words before the statement, up to the group's id.
        authentication: The group's key as the tree holds it.
        where: The group, for the warnings.
    """
    if not authentication:
        return []
    held = stored_by_junos(authentication)
    if held is None:
        typed = typed_key(authentication)
        if typed is None or typed[0] not in _VRRP_KEY_TYPES:
            return ["# review: " + review(
                why_not_written(authentication, "Junos"), where,
            )]
        kind, longest = _VRRP_KEY_TYPES[typed[0]]
        if len(typed[1]) > longest:
            return ["# review: " + review(
                f"the source's authentication key is longer than the {longest} "
                f"characters Junos takes for authentication-type {kind}, so the "
                "group is written with none",
                where,
            )]
        held = (kind, typed[1])
    return [
        f"{stem} authentication-type {held[0]}",
        f"{stem} authentication-key {_quote_if_needed(held[1])}",
    ]


#: The IPv6 link-local addresses, which a ``vrrp-inet6-group`` states as
#: its ``virtual-link-local-address``.
_LINK_LOCAL = ipaddress.IPv6Network("fe80::/10")

#: The longest IPv6 advertisement interval Junos takes, in seconds
#: (Juniper's ``inet6-advertise-interval``: 100 through 40,000
#: milliseconds).
_LONGEST_INET6_INTERVAL = 40


def _ipv6_int(text: str) -> int | None:
    """The address *text* as an integer, or ``None`` where it is not
    an IPv6 address."""
    try:
        return int(ipaddress.IPv6Address(text))
    except ValueError:
        return None


def _mask6(length: int) -> int:
    """The IPv6 netmask of *length* bits, as an integer."""
    return ((1 << 128) - 1) ^ ((1 << (128 - length)) - 1)


def _link_local(text: str) -> bool:
    """Whether *text* is an IPv6 link-local address."""
    value = _ipv6_int(text)
    return value is not None and ipaddress.IPv6Address(value) in _LINK_LOCAL


#: Juniper's largest ``priority-cost``.
_LARGEST_PRIORITY_COST = 254


def _track_lines(head: str, group: Any, where: str) -> list[str]:
    """``<head> track interface <name>`` for each interface *group*
    tracks, with ``priority-cost <cost>`` where the tree holds its
    decrement (``track_decrements``).  A decrement past Juniper's 254
    is not written: a review line says so, and the interface is
    tracked without it."""
    out: list[str] = []
    for tracked in group.track_interfaces:
        cost = group.track_decrements.get(tracked)
        if cost is not None and cost > _LARGEST_PRIORITY_COST:
            out.append("# review: " + review(
                f"vrrp group {group.group_id} tracks {tracked} by a "
                f"decrement of {cost}, past the largest priority-cost "
                f"Junos takes ({_LARGEST_PRIORITY_COST}): written without it",
                where,
            ))
            cost = None
        out.append(
            f"{head} track interface {tracked}"
            + ("" if cost is None else f" priority-cost {cost}")
        )
    return out


def _vrrp6_placement(
    addresses: list[Any], vrrp_groups: list[Any],
) -> tuple[list[list[Any]], list[Any]]:
    """The VRRP groups whose IPv6 virtual addresses are written under
    each IPv6 address of a unit, one list for each address in the
    order of *addresses*; and the groups that have IPv6 virtual
    addresses and no IPv6 address of the unit to be written under.

    Juniper documents IPv6 VRRP as a ``vrrp-inet6-group`` under a
    ``family inet6 address``.  A group is written once: under the first
    address whose subnet holds one of its virtual addresses that is not
    link-local, else under the first address of the unit that is not
    link-local, else under its first.  Each virtual address is looked
    up once for each prefix length the unit's addresses have, as
    :func:`_vrrp_placement` does.  A group of another protocol is left
    out here as there.
    """
    placed: list[list[Any]] = [[] for _ in addresses]
    unplaced: list[Any] = []
    first_of: dict[tuple[int, int], int] = {}
    primary: int | None = None
    for at, addr in enumerate(addresses):
        value = _ipv6_int(addr.ip)
        length = addr.prefix_length
        if value is None or not 0 <= length <= 128:
            continue
        if primary is None and ipaddress.IPv6Address(value) not in _LINK_LOCAL:
            primary = at
        first_of.setdefault((length, value & _mask6(length)), at)
    lengths = sorted({key[0] for key in first_of})
    for group in vrrp_groups:
        if group.mode != "vrrp" or not group.virtual_ipv6s:
            continue
        if not addresses:
            unplaced.append(group)
            continue
        at = next(
            (
                first_of[(length, value & _mask6(length))]
                for vip in group.virtual_ipv6s
                if (value := _ipv6_int(vip)) is not None
                and ipaddress.IPv6Address(value) not in _LINK_LOCAL
                for length in lengths
                if (length, value & _mask6(length)) in first_of
            ),
            primary if primary is not None else 0,
        )
        placed[at].append(group)
    return placed, unplaced


def _emit_vrrp6_groups_for_address(
    out: list[str], parent: str, unit_num: int, addr: Any, groups: list[Any],
) -> None:
    """Emit the ``vrrp-inet6-group`` set-lines of the groups
    :func:`_vrrp6_placement` put under the IPv6 address *addr*.

    A virtual address in ``fe80::/10`` is the group's
    ``virtual-link-local-address``, which takes one; any other is a
    ``virtual-inet6-address``.  The interval is Juniper's
    ``inet6-advertise-interval``, in milliseconds.  Juniper documents
    VRRP authentication for IPv4 only, so a group's authentication is
    written in its ``vrrp-group`` alone.  What the IPv6 group cannot
    hold is said in a review line that holds the job.
    """
    if not groups:
        return
    prefix = (
        f"set interfaces {parent} unit {unit_num} family inet6 address "
        f"{addr.ip}/{addr.prefix_length} vrrp-inet6-group"
    )
    where = f"interfaces {parent} unit {unit_num}"
    for group in groups:
        gid = group.group_id
        own = [vip for vip in group.virtual_ipv6s if not _link_local(vip)]
        link_local = [vip for vip in group.virtual_ipv6s if _link_local(vip)]
        out.extend(f"{prefix} {gid} virtual-inet6-address {vip}" for vip in own)
        if link_local:
            out.append(f"{prefix} {gid} virtual-link-local-address {link_local[0]}")
        if len(link_local) > 1:
            out.append("# review: " + review(
                f"vrrp-inet6-group {gid} takes one virtual link-local "
                f"address, so {', '.join(link_local[1:])} is not written",
                where,
            ))
        if group.priority != 100:
            out.append(f"{prefix} {gid} priority {group.priority}")
        out.append(f"{prefix} {gid} {'preempt' if group.preempt else 'no-preempt'}")
        interval = group.advertisement_interval
        if 1 < interval <= _LONGEST_INET6_INTERVAL:
            out.append(f"{prefix} {gid} inet6-advertise-interval {interval * 1000}")
        elif interval > _LONGEST_INET6_INTERVAL:
            out.append("# review: " + review(
                f"vrrp-inet6-group {gid} is written without its advertisement "
                f"interval of {interval} seconds: Junos takes at most "
                f"{_LONGEST_INET6_INTERVAL} for an IPv6 group",
                where,
            ))
        out.extend(_track_lines(f"{prefix} {gid}", group, where))
        if group.authentication:
            out.append("# review: " + review(
                f"vrrp-inet6-group {gid} is written without its "
                f"authentication: Juniper documents VRRP authentication for "
                f"IPv4 groups only",
                where,
            ))


def _say_vrrp6_unplaced(
    out: list[str], parent: str, unit_num: int, groups: list[Any],
) -> None:
    """A review line, which holds the job, for each group whose IPv6
    virtual addresses are not written because the unit has no IPv6
    address for a ``vrrp-inet6-group`` to be under
    (:func:`_vrrp6_placement`)."""
    for group in groups:
        out.append("# review: " + review(
            f"the IPv6 virtual addresses of VRRP group {group.group_id} are "
            f"not written: Junos states them in a vrrp-inet6-group under an "
            f"IPv6 address of the unit, and the unit has none",
            f"interfaces {parent} unit {unit_num}",
        ))


def _say_fhrp_left_out(
    out: list[str], parent: str, unit_num: int, iface: Any,
) -> None:
    """A review line, which holds the job, for each group of *iface*
    that no line of the unit writes: an HSRP or CARP group, which
    Junos has no form for (:func:`_vrrp_placement`), and a VRRP group
    whose IPv4 virtual addresses have no IPv4 address of the unit to
    be written under.  The IPv6 virtual addresses of a VRRP group with
    nowhere to go are :func:`_say_vrrp6_unplaced`'s."""
    for group in iface.vrrp_groups:
        if group.mode != "vrrp":
            out.append("# review: " + review(
                f"{group.mode.upper()} group {group.group_id} is not "
                f"written: Junos has no {group.mode.upper()}",
                f"interfaces {parent} unit {unit_num}",
            ))
        elif group.virtual_ips and not iface.ipv4_addresses:
            out.append("# review: " + review(
                f"the IPv4 virtual addresses of VRRP group "
                f"{group.group_id} are not written: Junos states them in "
                f"a vrrp-group under an IPv4 address of the unit, and the "
                f"unit has none",
                f"interfaces {parent} unit {unit_num}",
            ))


def _written_vrrp_groups(iface: Any) -> list[Any]:
    """The VRRP groups of *iface* that a line of the output writes:
    those :func:`_vrrp_placement` puts under an IPv4 address of it, and
    those :func:`_vrrp6_placement` puts under an IPv6 one."""
    placed = _vrrp_placement(iface.ipv4_addresses, iface.vrrp_groups)
    placed6, _ = _vrrp6_placement(iface.ipv6_addresses, iface.vrrp_groups)
    written = {id(group) for groups in placed for group, _ in groups}
    written |= {id(group) for groups in placed6 for group in groups}
    return [group for group in iface.vrrp_groups if id(group) in written]


def _vrrp_version_3(tree: Any) -> bool:
    """Whether the output states ``protocols vrrp version-3``.

    Junos turns version 3 on for every VRRP group of the device at once
    (``set protocols vrrp version-3``, which the parser reads), so one
    version is chosen for all of them: version 3 where as many of the
    groups written state 3 as state 2 or more (``vrrp_version``), as
    the NX-OS and OS10 renderers choose; and no statement where none
    states 3 or more state 2.  What Junos runs without the statement is
    not established (``VRRP_VERSION_NOT_STATED``), so a group of
    version 2 is written as before, and the matrix declares the path.
    Every group whose source states another version than the output, or
    none on a device written to version 3, is said
    (:func:`_say_vrrp_version`).
    """
    stated = [
        group.vrrp_version for iface in tree.interfaces
        # A member link is written as its bundle's member alone.
        if not iface.lag_member_of
        for group in _written_vrrp_groups(iface) if group.vrrp_version is not None
    ]
    return bool(stated) and stated.count(3) >= stated.count(2)


def _say_vrrp_version(
    out: list[str], parent: str, unit_num: int, iface: Any, version_3: bool,
) -> None:
    """A review line, which holds the job, for each VRRP group of
    *iface* the output writes in another version than its source
    states, or in version 3 where its source states none
    (:func:`_vrrp_version_3`).  A group of version 2, or one that
    states none, on a device written without ``version-3`` is the
    matrix's to declare, and not said here."""
    where = f"interfaces {parent} unit {unit_num}"
    for group in _written_vrrp_groups(iface):
        if version_3 and group.vrrp_version == 2:
            out.append("# review: " + review(
                f"the source states VRRP version 2 for group "
                f"{group.group_id}; the output states protocols vrrp "
                f"version-3, as no fewer groups here state 3 than 2, and "
                f"Junos runs one version for every group -- a router of the "
                f"group that runs version 2 does not peer with it",
                where,
            ))
        elif version_3 and group.vrrp_version is None:
            out.append("# review: " + review(
                f"the source states no VRRP version for group "
                f"{group.group_id}; the output states protocols vrrp "
                f"version-3, as no fewer groups here state 3 than 2, so the "
                f"group runs version 3 -- check the version the group's other "
                f"routers run",
                where,
            ))
        elif not version_3 and group.vrrp_version == 3:
            out.append("# review: " + review(
                f"the source states VRRP version 3 for group "
                f"{group.group_id}; the output does not state protocols "
                f"vrrp version-3, as more groups here state 2 than 3, and "
                f"Junos runs one version for every group -- a "
                f"router of the group that runs version 3 does not peer "
                f"with it",
                where,
            ))


#: The ids that are VLAN ids.  (Whether a list of them is every VLAN,
#: which is what `vlan members all` stands for, is asked of
#: ``is_every_vlan``, as every renderer asks it.)
_VLAN_IDS = frozenset(range(1, 4095))

#: The longest run of consecutive VLANs a trunk names one by one.  It
#: is the width up to which a list is read as a specific statement
#: (and its VLANs made), so every such list is written as before.
_LONGEST_RUN_BY_NAME = TRUNK_ALLOWED_SPECIFICITY_BOUND


def _runs_of_ids(ids: list[int]) -> list[tuple[int, int]]:
    """The list as runs of consecutive ids, ``(first, last)`` each,
    in the order the list has them.

    ``[10, 11, 12, 20]`` is ``[(10, 12), (20, 20)]``.  A run is ids
    that follow one another in the list AND in number, so a list
    that is not in order comes back in its own order.
    """
    runs: list[tuple[int, int]] = []
    for vid in ids:
        if runs and vid == runs[-1][1] + 1:
            runs[-1] = (runs[-1][0], vid)
        else:
            runs.append((vid, vid))
    return runs


def _layer2_lines(
    name: str, iface: CanonicalInterface, vlan_name_by_id: dict[int, str],
) -> list[str]:
    """The ``unit 0 family ethernet-switching`` lines, and the
    ``native-vlan-id``, that write *iface*'s Layer 2 on the interface
    *name*; none for a port that states no switchport mode.

    Junos models L2 ports as ``unit 0 family ethernet-switching`` with
    ``interface-mode access|trunk`` and ``vlan members`` (a name, an id
    or a range of ids).  ``trunk_native_vlan`` surfaces as
    ``native-vlan-id <vid>`` at the iface level.
    """
    out: list[str] = []
    if iface.switchport_mode == "access":
        out.append(
            f"set interfaces {name} unit 0 family ethernet-switching "
            f"interface-mode access"
        )
        if iface.access_vlan is not None:
            # By name where the output defines the VLAN; by id where
            # it does not (see the trunk branch).
            vname = vlan_name_by_id.get(iface.access_vlan)
            member = (
                str(iface.access_vlan) if vname is None
                else _quote_if_needed(vname)
            )
            out.append(
                f"set interfaces {name} unit 0 family "
                f"ethernet-switching vlan members {member}"
            )
    elif iface.switchport_mode == "trunk":
        out.append(
            f"set interfaces {name} unit 0 family ethernet-switching "
            f"interface-mode trunk"
        )
        # `vlan members all` is every VLAN the switch has and every
        # VLAN it is given later.  Only a list of every id says that.
        # A list that leaves ids out (`2-4094`, `1-99,101-4094`) was
        # written as `all` as well when it was long enough, and the
        # VLANs it left out were back on the trunk.  Junos takes ids
        # and ranges of ids as members beside names, so such a list
        # is written as it stands.
        if is_every_vlan(iface.trunk_allowed_vlans):
            out.append(
                f"set interfaces {name} unit 0 family "
                f"ethernet-switching vlan members all"
            )
        else:
            # 0 and 4095 are not VLAN ids, and no parser here makes
            # them; a tree built by hand could.
            allowed = [
                vid for vid in iface.trunk_allowed_vlans
                if vid in _VLAN_IDS
            ]
            member_lines: list[str] = []
            for first, last in _runs_of_ids(allowed):
                run = range(first, last + 1)
                if len(run) <= _LONGEST_RUN_BY_NAME and all(
                    vid in vlan_name_by_id for vid in run
                ):
                    # VLANs the output defines: by name, as Junos
                    # prints them.  (A longer run of them is the range
                    # below: it names the same VLANs in one line, where
                    # a config that defines every VLAN would have
                    # thousands of lines on every trunk.)
                    members = [
                        _quote_if_needed(vlan_name_by_id[vid])
                        for vid in run
                    ]
                else:
                    # Ids with no VLAN of their own here (a wide range
                    # is mostly those): the ids, as one range.  A name
                    # for each would be a VLAN the output does not
                    # define.
                    members = [
                        str(first) if first == last
                        else f"{first}-{last}"
                    ]
                for member in members:
                    member_lines.append(
                        f"set interfaces {name} unit 0 family "
                        f"ethernet-switching vlan members {member}"
                    )
            # A wide list is a range or two.  What is a line each is a
            # run of the list, and a VLAN named in a short run: a list
            # of every other id is two thousand lines.  One port's
            # lines are counted before they join the output, so that a
            # render stops at the limit and not at its end.
            charge(
                "text", sum(map(len, member_lines)) + len(member_lines),
                f"{len(member_lines):,} 'vlan members' lines for one port",
            )
            out.extend(member_lines)
        if iface.trunk_native_vlan is not None:
            out.append(
                f"set interfaces {name} native-vlan-id "
                f"{iface.trunk_native_vlan}"
            )
    elif a_mode_not_written("juniper_junos", iface.switchport_mode):
        out.append("# review: " + mode_not_written_review(
            "Junos", iface, name, f"set interfaces {name}",
        ))
    return out


#: A port that states nothing of its VLANs, as :func:`_layer2` gives it.
_NO_LAYER2: tuple[Any, ...] = (None, None, frozenset(), None)


def _layer2(iface: CanonicalInterface) -> tuple[Any, ...]:
    """What *iface* states of its VLANs: its switchport mode, its access
    VLAN, the set its trunk allows and its native VLAN."""
    return (
        iface.switchport_mode,
        iface.access_vlan,
        frozenset(iface.trunk_allowed_vlans or ()),
        iface.trunk_native_vlan,
    )


def _what_each_bundle_carries(
    tree: CanonicalIntent,
) -> tuple[
    dict[str, tuple[Any, ...]],
    dict[str, tuple[str | None, CanonicalInterface]],
]:
    """What each bundle that has members carries at Layer 2, and the
    bundles written with what their members state.

    A bundle carries what its own record states.  Where that is
    nothing, or the bundle has no record, and every member states the
    same, the bundle carries that and is written with it: IOS-XE,
    NX-OS and EOS print a port-channel's switchport lines on each of
    its members, and an AOS-S trunk's VLANs can be listed by its
    ports' names, so what the members state alike is the bundle's.
    Members that state different things lend the bundle nothing.

    Returns:
        ``(carried, lent)``, both by the bundle's name as
        ``lag_member_of`` gives it: the Layer 2 (:func:`_layer2`) each
        bundle carries, and for a bundle written with its members'
        lines, the name of its own record (``None`` where it has none)
        and the member whose lines it is written with.
    """
    by_name = {i.name: i for i in tree.interfaces}
    by_fold = {i.name.casefold(): i for i in tree.interfaces}
    members: dict[str, list[CanonicalInterface]] = {}
    for iface in tree.interfaces:
        if iface.lag_member_of:
            members.setdefault(iface.lag_member_of, []).append(iface)
    carried: dict[str, tuple[Any, ...]] = {}
    lent: dict[str, tuple[str | None, CanonicalInterface]] = {}
    for bundle, ports in members.items():
        own = by_name.get(bundle) or by_fold.get(bundle.casefold())
        if own is not None and _layer2(own) != _NO_LAYER2:
            carried[bundle] = _layer2(own)
            continue
        stated = {_layer2(port) for port in ports}
        if len(stated) == 1 and stated != {_NO_LAYER2}:
            carried[bundle] = stated.pop()
            lent[bundle] = (own.name if own is not None else None, ports[0])
    return carried, lent


def _what_a_member_states_alone(
    iface: CanonicalInterface, carried: tuple[Any, ...] | None,
) -> list[str]:
    """What the member link *iface* states of a unit that its bundle,
    which carries *carried* at Layer 2, does not: nothing writes it."""
    alone: list[str] = []
    if _layer2(iface) not in (_NO_LAYER2, carried):
        alone.append("its VLANs")
    if iface.ipv4_addresses or iface.ipv6_addresses:
        alone.append("its addresses")
    if iface.vrrp_groups:
        alone.append("its VRRP groups")
    if iface.dhcp_client or iface.dhcp_client_v6:
        alone.append("its DHCP client")
    if iface.dot1q_vlan is not None:
        alone.append("its 802.1Q tag")
    return alone


_QUOTE_NEEDED_RE = re.compile(r"[\s\"';$`\\]")

# Junos physical port-name shapes.  Used by the empty-stub
# elision predicate to decide whether a content-free canonical
# iface is "really there" (Junos source with Tier-3 L2 grammar
# the parser couldn't surface) and therefore needs the bare
# placeholder for parse->render->parse stability.  Matches the
# core families from the ``port_names`` module's
# ``classify_port_name``: media+FPC/PIC/port (``ge-0/0/24``),
# router-style fxp0 / me0, and the loopback / irb base names.
# Sub-interfaces (``ge-0/0/0.100``, ``irb.1``) deliberately
# don't match — they're logical-only and an empty sub-iface in
# canonical means "no logical attributes", which is fine to drop.
_IS_JUNOS_PHYSICAL_PORT_RE = re.compile(
    r"^(?:"
    r"(?:[a-z]{2,4})-\d+/\d+/\d+"     # ge-X/Y/Z, xe-, et-, mge-, etc.
    r"|fxp\d+|me\d+|vme|lo\d+|irb"   # mgmt + loopback + irb base
    r")$"
)

# ``<port>.<unit>`` — e.g. ``ge-0/0/0.100``: a parent shape whose
# unit 0 is split as well (``_split_subiface_name`` splits a unit
# above 0 of any parent, and unit 0 of a device that takes a tagging
# statement).
#
# Optional ``:<channel>`` segment after the port index covers
# channelized (break-out) ports — ``xe-0/0/6:2`` is channel 2 of
# physical 6, and ``xe-0/0/6:2.10`` is its unit 10.  QFX 10K /
# 100G platforms expose split-out interfaces this way; without
# the colon in the regex the render fell through to the top-
# level branch and emitted the malformed double-suffix form
# (``set interfaces xe-0/0/6:2.10 unit 0 ...``) instead of the
# native (``set interfaces xe-0/0/6:2 unit 10 ...``), breaking
# round-trip on any config with channelized sub-interfaces.
_SUBIFACE_RE = re.compile(
    r"^(?P<parent>[A-Za-z]+-\d+/\d+/\d+(?::\d+)?)\.(?P<unit>\d+)$"
)


# Logical SVI names where the trailing ``.<N>`` IS the Junos unit
# number (``irb.10`` is shorthand for ``irb unit 10``; same for
# ``vlan.<N>`` on older platforms).  The render path treats these
# the same as physical sub-interfaces — split into parent + unit
# so the emitted ``set interfaces`` lines use Junos's native
# grammar (``set interfaces irb unit 10 family inet address ...``)
# rather than the malformed double-unit form (``irb.10 unit 0
# family ...``) that the iface loop's regular branch would
# otherwise produce.  Issue #3 in user_smoke_findings.md.
_LOGICAL_SVI_NAME_RE = re.compile(
    r"^(?P<parent>irb|vlan)\.(?P<unit>\d+)$"
)


# Pattern for extracting a digit suffix from a canonical LAG name.
# ``Port-Channel10`` -> ``10``; ``Trk1`` -> ``1``; ``bond5`` -> ``5``.
# Digits anchored at the END of the name to handle shapes where the
# vendor prefix is not separated by a delimiter.
_LAG_DIGIT_SUFFIX_RE = re.compile(r"(?<!\d)(\d+)\s*$")


def _number_a_name_ends_in(name: str) -> int | None:
    """``10`` for ``Port-Channel10``, ``1`` for ``Trk1``; ``None`` for
    a name that ends in no digits, or in more than an integer is
    converted from."""
    m = _LAG_DIGIT_SUFFIX_RE.search(name)
    if m is None:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


def _bundle_numbers(tree: CanonicalIntent) -> dict[str, int]:
    """The ``ae`` number of each bundle of *tree*, by the name the tree
    gives it: every LAG, then every bundle that only a member names
    (``lag_member_of``).

    No two bundles have one number.  A bundle named ``ae<N>`` is that
    one.  Then a bundle whose name ends in digits takes that number, the
    first of two that end in the same one, where it is free: no bundle
    has it, and no ``ae<N>`` among the tree's interfaces.  Only then
    does each other bundle take the lowest free number.  Numbered in one
    pass, with a count of their own, the others were given a number a
    LAG's name had taken or took later: ``bond0`` and ``bond-wan`` were
    both ``ae0``, one bundle of the ports of two.
    """
    names = list(dict.fromkeys([
        *(lag.name for lag in tree.lags),
        *(iface.lag_member_of for iface in tree.interfaces if iface.lag_member_of),
    ]))
    ending = {name: _number_a_name_ends_in(name) for name in names}
    numbers = {
        name: number for name, number in ending.items()
        if number is not None and name == f"ae{number}"
    }
    taken = set(numbers.values())
    devices = {iface.name.partition(".")[0] for iface in tree.interfaces}
    for name, number in ending.items():
        if (
            number is not None and name not in numbers
            and number not in taken and f"ae{number}" not in devices
        ):
            numbers[name] = number
            taken.add(number)
    free = 0
    for name in names:
        if name in numbers:
            continue
        while free in taken or f"ae{free}" in devices:
            free += 1
        numbers[name] = free
        taken.add(free)
    return numbers


#: A word of an output line: a quoted text is one word, quotes and all.
_OUTPUT_WORD_RE = re.compile(r'"[^"]*"|[^\s"]+')

#: The most words of a LAG's name that the output's lines are searched
#: for.  A config is whatever was pasted: with no such bound a name of
#: each length, and a line as long, cost the square of the text.
_WORDS_LOOKED_FOR = 8


def _bundles_by_another_name(
    lines: list[str], ae_by_bundle: dict[str, str],
) -> list[tuple[str, str]]:
    """Each bundle, and its ``ae<N>``, that a line of *lines* has by the
    tree's name for it where that is not its ``ae<N>``.

    A line has an interface's name after ``set interfaces`` or after the
    word ``interface`` (a routing instance's, a DHCP group's, a tracked
    one), with a unit or without.  The same word elsewhere is no such
    name: a VLAN can be called ``uplink`` beside a LAG ``uplink``.  A
    name of several words (``lacp trunk``) is written as it stands, with
    no quotes, and is read as that many words.  A name of more than
    :data:`_WORDS_LOOKED_FOR` words is not looked for and is always in
    the answer.
    """
    others = {bundle: ae for bundle, ae in ae_by_bundle.items() if bundle != ae}
    sizes = sorted({
        size for size in (len(bundle.split()) for bundle in others)
        if size <= _WORDS_LOOKED_FOR
    })
    found: set[str] = set()
    for line in ticked(lines):
        if not sizes or line.startswith("#"):
            continue
        for name in _names_a_line_may_have(line, sizes):
            device, _, unit = name.rpartition(".")
            found.update({name, device} if unit.isdecimal() else {name})
    return [
        (bundle, ae) for bundle, ae in others.items()
        if len(bundle.split()) > _WORDS_LOOKED_FOR or " ".join(bundle.split()) in found
    ]


def _names_a_line_may_have(line: str, sizes: list[int]) -> Iterator[str]:
    """The words of *line* that stand where an interface's name does, as
    one name of each number of words in *sizes* (in rising order) that
    the line has."""
    words = _OUTPUT_WORD_RE.findall(line)
    for start, word in enumerate(words, 1):
        if word != "interface" and not (start == 2 and words[:2] == ["set", "interfaces"]):
            continue
        for size in sizes:
            if start + size > len(words):
                break
            yield " ".join(words[start:start + size])


#: The protocol MTU of a Junos Ethernet device that states no ``mtu``
#: (its media MTU, 1514, less the Ethernet header).
_DEFAULT_PROTOCOL_MTU = 1500


def _media_mtu_written(device: str, payload: int, tags: int) -> int:
    """The media ``mtu`` of *device* for the tree's MTU, the payload:
    the Ethernet header added, and 4 bytes for each of the *tags* its
    tagging statement names (``TAGGING_STATEMENT_TAGS``; an IRB unit is
    no tag on ``irb``) -- ``MTU_BEYOND_THE_PAYLOAD`` in
    ``codecs/_helpers.py``.  Copied as
    it stood, IOS-XE ``mtu 9000`` was Junos ``mtu 9000``, an IP MTU of
    8986.  A device whose media MTU counts no Ethernet header, or
    whose name the classifier does not read, is written as it stands
    (:func:`.port_names.media_mtu_counts_a_header`)."""
    if not media_mtu_counts_a_header(device):
        return payload
    return mtu_written(
        "juniper_junos", payload, tags=tags if media_mtu_counts_a_tag(device) else 0,
    )


def _emit_unit_mtu(
    out: list[str],
    parent: str,
    unit_num: int,
    iface: CanonicalInterface,
    device_mtu: int | None,
    device_media_mtu: int | None = None,
) -> None:
    """Write a unit's MTUs as ``family <f> mtu``, for each family it has.

    Junos has no ``mtu`` on a unit: the protocol MTU is set per
    family.  ``family inet`` takes the IP MTU (``ip_mtu``, else the
    unit's ``mtu``) and ``family inet6`` the IPv6 MTU (``ipv6_mtu``,
    else the unit's ``mtu``), and the parser reads them back so.
    Unit 0 is the device's own record, whose ``mtu`` is the device's
    media MTU: only an IP MTU or an IPv6 MTU is written there.  A
    unit with no address takes its ``mtu`` on ``family inet``, the
    family an MTU stated without one is for (an unnumbered ``st0``
    unit's only family line is often its ``family inet mtu``); a unit
    with an IP MTU has ``family inet``, and one with an IPv6 MTU
    ``family inet6``.  Juniper requires
    the device's media MTU to hold a family MTU and its encapsulation
    overhead, so where the device states no MTU (and the unit's is
    above the default protocol MTU) or a smaller one, a review line
    says so.  *device_mtu* is the tree's MTU of the device, the
    payload, which already leaves the overhead out where the device
    counts an Ethernet header; on any other device it is the number
    as it stands, whose overhead is not computed here.
    *device_media_mtu* is the device's ``mtu`` as it is written.
    """
    families = []
    if iface.ipv4_addresses or iface.dhcp_client or iface.ip_mtu is not None:
        families.append("inet")
    if (
        iface.ipv6_addresses or iface.dhcp_client_v6 in _IPV6_CLIENT_TYPE
        or iface.ipv6_mtu is not None
    ):
        families.append("inet6")
    if not families:
        families.append("inet")
    unit_mtu = None if unit_num == 0 else iface.mtu
    of_family = {
        "inet": unit_mtu if iface.ip_mtu is None else iface.ip_mtu,
        "inet6": unit_mtu if iface.ipv6_mtu is None else iface.ipv6_mtu,
    }
    mtus = {f: of_family[f] for f in families if of_family[f] is not None}
    if not mtus:
        return
    largest = max(mtus.values())
    if device_mtu is None:
        too_small = largest > _DEFAULT_PROTOCOL_MTU
    elif media_mtu_counts_a_header(parent):
        too_small = device_mtu < largest
    else:
        too_small = device_mtu <= largest
    if too_small:
        written = device_mtu if device_media_mtu is None else device_media_mtu
        stated = "no mtu" if device_mtu is None else f"mtu {written}"
        out.append(
            f"# review: family mtu {largest} of {parent} unit "
            f"{unit_num} needs a media MTU on {parent} of at least that "
            f"plus the encapsulation overhead; {parent} states {stated}"
        )
    for family, value in mtus.items():
        out.append(
            f"set interfaces {parent} unit {unit_num} "
            f"family {family} mtu {value}"
        )


#: The statement an Ethernet device is given for the tags of its units
#: (Juniper, "Binding VLAN IDs to Logical Interfaces"): ``vlan-tagging``
#: where each is a unit of one tag, ``stacked-vlan-tagging`` where each
#: is a unit of two, and "to support mixed tagging, include the
#: flexible-vlan-tagging statement instead".  Keyed by whether a unit
#: has an inner tag.
_TAGGING: dict[frozenset[bool], str] = {
    frozenset({False}): "vlan-tagging",
    frozenset({True}): "stacked-vlan-tagging",
    frozenset({False, True}): "flexible-vlan-tagging",
}


class _DeviceTags(NamedTuple):
    """What each Ethernet device whose units carry tags is told about
    them, written once, ahead of the first of its units' tags.

    Attributes:
        statements: The device's tagging statement (:data:`_TAGGING`).
        native: The ``native-vlan-id`` of a routed device (Junos
            ``set interfaces <device> native-vlan-id <id>``): the tag
            of its unit that takes its untagged frames, the one the
            tree marks ``dot1q_native``.
        untagged: The units with an address and no tag
            (:func:`_untagged_units`).
        written: The devices already told.
    """

    statements: dict[str, str]
    native: dict[str, int]
    untagged: dict[str, list[int]]
    written: set[str]


def _device_tags(interfaces: list[CanonicalInterface]) -> _DeviceTags:
    """What each Ethernet device whose units carry tags is told.

    A unit's ``vlan-id`` is taken only on a device that says its
    frames are tagged, and the statement is the device's, not the
    unit's: the renderer wrote neither, so every tagged unit it
    wrote was on a device that does not take one, Junos to Junos
    included (two committed captures say ``vlan-tagging``).  A routed
    device with a native VLAN is given ``flexible-vlan-tagging`` and
    its ``native-vlan-id`` ("To accept untagged packets, include the
    native-vlan-id statement and the flexible-vlan-tagging statement",
    Juniper, "Configuring Tagged Interface with multiple tagged vlans
    and native vlan"): written ``vlan-tagging`` alone, the unit of the
    native VLAN no longer took the device's untagged frames, in an
    output that commits.
    """
    kinds: dict[str, set[bool]] = {}
    routed_native: dict[str, int] = {}
    for iface in interfaces:
        parent, _unit = _split_subiface_name(iface.name)
        if iface.dot1q_vlan is None:
            continue
        device = iface.name if parent is None else parent
        if iface.dot1q_native and iface.dot1q_inner_vlan is None:
            routed_native.setdefault(device, iface.dot1q_vlan)
        if takes_vlan_tagging(device):
            kinds.setdefault(device, set()).add(
                iface.dot1q_inner_vlan is not None,
            )
    native = {d: v for d, v in routed_native.items() if d in kinds}
    statements = {
        device: (
            "flexible-vlan-tagging" if device in native
            else _TAGGING[frozenset(two)]
        )
        for device, two in kinds.items()
    }
    return _DeviceTags(
        statements, native, _untagged_units(interfaces, statements), set(),
    )


def _untagged_units(
    interfaces: list[CanonicalInterface], statements: dict[str, str],
) -> dict[str, list[int]]:
    """The units with an address and no tag, of each device that has
    tagged units.

    A Cisco router-on-a-stick has one: an address on the port beside
    its tagged sub-interfaces.  Juniper documents untagged frames on
    a tagged device through ``native-vlan-id`` ("to accept untagged
    packets", with ``flexible-vlan-tagging``) and a unit whose
    ``vlan-id`` is that id; a unit with no ``vlan-id`` there is not
    described, and a forum report has such a commit refused (an SRX).  The
    output cannot choose the id without a guess, so the unit is
    written as it stands and a review line says what is not
    established.
    """
    found: dict[str, list[int]] = {}
    for iface in interfaces:
        if iface.dot1q_vlan is not None or not (
            iface.ipv4_addresses or iface.ipv6_addresses
            or iface.dhcp_client or iface.dhcp_client_v6
        ):
            continue
        parent, unit = _split_subiface_name(iface.name)
        device, unit = (iface.name, 0) if parent is None else (parent, unit or 0)
        if device in statements:
            found.setdefault(device, []).append(unit)
    return found


def _emit_unit_tags(
    out: list[str],
    device: str,
    unit: int,
    iface: CanonicalInterface,
    tags: _DeviceTags,
) -> None:
    """The tags of unit *unit* of *device*: ``vlan-id <tag>``, or
    ``vlan-tags outer <tag> inner <tag>`` for a unit of two (Juniper's
    "vlan-tags outer tpid.<vlan-id> inner tpid.vlan-id;"; the TPID may
    be left out).  Ahead of a device's first unit, what the device is
    told (:class:`_DeviceTags`): its tagging statement, its native
    VLAN, and a review line for each of its units that has no tag."""
    statement = tags.statements.get(device)
    if statement is not None and device not in tags.written:
        tags.written.add(device)
        out.append(f"set interfaces {device} {statement}")
        if device in tags.native:
            out.append(
                f"set interfaces {device} native-vlan-id {tags.native[device]}"
            )
        for bare in tags.untagged.get(device, []):
            out.append(
                f"# review: {device} unit {bare} has no tag, beside units "
                f"under {statement}: Juniper documents untagged frames on "
                f"such a device only through native-vlan-id (with "
                f"flexible-vlan-tagging) and a unit of that vlan-id -- not "
                f"established that a unit with no tag commits there"
            )
    if iface.dot1q_inner_vlan is not None:
        out.append(
            f"set interfaces {device} unit {unit} vlan-tags outer "
            f"{iface.dot1q_vlan} inner {iface.dot1q_inner_vlan}"
        )
    else:
        out.append(
            f"set interfaces {device} unit {unit} vlan-id {iface.dot1q_vlan}"
        )


#: ``client-type`` of a unit's ``family inet6 dhcpv6-client``, by the way
#: the interface takes its IPv6 address (Juniper, "client-type"):
#: ``autoconfig`` "for router advertisement", whose flags say whether it
#: asks a server as well; ``stateful`` for an address from the server.
_IPV6_CLIENT_TYPE = {"dhcp6": "stateful", "slaac": "autoconfig"}


def _ipv6_client_lines(device: str, unit: int, iface) -> list[str]:
    """The lines of an interface that takes its IPv6 address from the
    network, under its unit, or a comment line for the operator where
    they are not written.

    Juniper's "dhcpv6-client" page calls three statements of the block
    mandatory: ``client-type``, ``client-ia-type`` and
    ``client-identifier``.  Up to 0.8.2 the block was written with none
    of them, and an interface that takes its address from a router's
    advertisements had no line at all.  The
    identity association asked for is that of an address (``ia-na``),
    not of a prefix, and the identifier is made from the link-layer
    address, as the page's example has it.
    """
    client = iface.dhcp_client_v6
    if not client:
        return []
    kind = _IPV6_CLIENT_TYPE.get(client)
    if kind is None:
        name = device if unit == 0 else f"{device}.{unit}"
        return ["# review: " + review(
            f"dhcp_client_v6={client} has no Junos equivalent on {name}"
        )]
    if iface.ipv6_addresses:
        return ["# review: " + review(
            ipv6_client_beside_an_address(client, "family inet6 dhcpv6-client"),
            f"interface {device} unit {unit}",
        )]
    block = f"set interfaces {device} unit {unit} family inet6 dhcpv6-client"
    return [
        f"{block} client-type {kind}",
        f"{block} client-ia-type ia-na",
        f"{block} client-identifier duid-type duid-ll",
    ]


def _tunnel_end_lines(device: str, unit: int, iface) -> list[str]:
    """The lines of a tunnel's two ends, under its unit, and a review
    line for an end that is not written.

    Juniper's statement page: "The source and destination options
    support IPv4 addresses"; its GRE page puts IPv6 ones at the same
    level on MX routers from 17.3R1 (and on QFX and EX switches the
    outer address must be IPv4).  The block is a ``gr-`` or ``ip-``
    device's, so a tunnel written under another name has its ends in a
    review line.  A source that is an interface, and a destination that
    is a host name, have no form the page shows, and are a review line
    each.  Up to 0.8.2 neither end was written, and the matrix listed
    the three paths unsupported.
    """
    source = iface.tunnel_source_address
    destination = iface.tunnel_destination
    if not (source or destination or iface.tunnel_source_interface):
        return []
    where = f"interface {device} unit {unit}"
    if not device.startswith(("gr-", "ip-")):
        return ["# review: " + review(
            f"{device} unit {unit} is a tunnel, and Junos states a tunnel's "
            f"ends under a gr- or ip- interface only: its ends are not "
            f"written",
            where,
        )]
    lines: list[str] = []
    if source and not iface.tunnel_source_interface and _an_address(source):
        lines.append(
            f"set interfaces {device} unit {unit} tunnel source {source}"
        )
    elif iface.tunnel_source_interface or source:
        lines.append("# review: " + review(
            f"the tunnel's source is "
            f"{iface.tunnel_source_interface or source}, and this codec "
            f"writes a source address only: the tunnel is written without "
            f"it",
            where,
        ))
    if destination:
        if _an_address(destination):
            lines.append(
                f"set interfaces {device} unit {unit} tunnel destination "
                f"{destination}"
            )
        else:
            lines.append("# review: " + review(
                f"the tunnel's destination is {destination}, and Junos takes "
                f"an address: the tunnel is written without it",
                where,
            ))
    return lines


def _an_address(word: str) -> bool:
    """Whether *word* is an IPv4 or IPv6 address, and nothing else."""
    try:
        ipaddress.ip_address(word)
    except ValueError:
        return False
    return True


def _split_subiface_name(name: str) -> tuple[str | None, int | None]:
    """Return ``(parent, unit)`` if *name* is a unit of an interface
    (``ge-0/0/0.100``, ``lo0.10``, ``ae1.10``), else ``(None, None)``.

    No Junos interface has a dot in its name: ``<parent>.<N>`` is how
    the tree names unit *N* of *parent* (the parser makes such a
    record of ``set interfaces <parent> unit N``), and the only form
    Junos takes for it is ``set interfaces <parent> unit N``.  Only a
    port shape (``ge-0/0/0``) was split once, and every other parent
    -- the ``lo0`` units of routing instances, ``st0`` tunnels, an
    ``ae`` or ``reth`` unit -- was written ``set interfaces lo0.10
    unit 0``: a name Junos refuses, and for a LAG unit its
    ``vlan-id`` gone, in jobs that said ``completed``.

    A unit 0 is split only of a device that takes a tagging
    statement (:func:`.port_names.takes_vlan_tagging`: a port, a channel of one,
    an ``ae`` or ``reth``), where the parser makes a record of it, of
    such a device only, when it carries a tag (its
    ``_tagged_units_0``), and the device's
    own record then holds no unit 0 of its own.  Of any other parent
    (``lo0.0``) it would be written as that interface's own unit 0,
    two interfaces in one.  ``irb.0`` and ``vlan.0`` are the
    caller's.  A unit longer than
    :data:`~netcanon.migration.canonical.port_names.UNIT_MAX_DIGITS`
    is no unit of any platform, and is not made a number.
    """
    m = _SUBIFACE_RE.match(name)
    if m is not None:
        try:
            return (m.group("parent"), int(m.group("unit")))
        except ValueError:
            return (None, None)
    split = split_unit(name)
    if split is None:
        return (None, None)
    parent, unit = split
    if (
        len(unit) > UNIT_MAX_DIGITS
        or any(char.isspace() for char in parent)
        or (not unit.strip("0") and not takes_vlan_tagging(parent))
    ):
        return (None, None)
    return (parent, int(unit))


def _is_md5crypt_tagged(hashed: str) -> bool:
    """Return True when ``hashed`` is a tagged form of md5crypt that
    Junos can consume via ``authentication encrypted-password``.

    The shared :func:`is_migratable` allowlist for Junos covers
    plaintext, the native ``junos:`` tag, and the bare ``$6$..`` /
    ``$1$..`` crypt strings (those classify as algorithm="plaintext"
    and pass through unconditionally).  It does NOT cover the
    Cisco-source canonical shapes ``md5crypt:$1$..`` and ``5 $1$..``
    where the algorithm token explicitly tags the payload.

    Junos's commit-time hasher recognises any ``$1$..`` payload
    regardless of how it was tagged on the canonical side, so the
    safe expansion is: when the algorithm is a known synonym for
    md5crypt AND the payload still starts with ``$1$``, treat it
    as locally-migratable.  Mirrors Arista's ``_ARISTA_SECRET_TYPE``
    table which maps both ``5`` and ``md5crypt`` to the same
    ``secret 5 ..`` emit form.
    """
    if not hashed:
        return False
    algorithm, payload = classify_hash(hashed)
    if algorithm not in ("md5crypt", "1", "5"):
        return False
    return payload.startswith("$1$")


def _v3_trap_host_lines(
    hosts: list[Any], users_written: dict[str, str],
) -> tuple[list[str], list[str]]:
    """What the output says of each SNMPv3 trap host of *hosts*, and the
    lines of those it writes.

    A host is written (:func:`~.snmp_notify.v3_host_lines`) where the
    output writes its user, in a group: Junos sends a user's
    notifications only where its group's VACM access names a notify
    view (Juniper, "SNMPv3 Traps"), and the group is what that access
    is written for.  Up to 0.8.2 every such host was a comment line.
    A host whose user is not written, or has no group, is a comment
    line still, which says why.

    Args:
        hosts: The trap hosts sent SNMPv3 notifications, in the tree's
            order.
        users_written: Each v3 user the output writes, to its group
            (``""`` for none).

    Returns:
        ``(said, lines)``: for each host of *hosts*, its comment line,
        or ``""`` where it is written; and the lines of those written.
    """
    said: list[str] = []
    written: list[tuple[str, str, str, str]] = []
    for host in hosts:
        where = f"set snmp v3 target-address <name> address {host.address}"
        if host.v3_user not in users_written:
            said.append(v3_trap_user_not_written("#", where, host.v3_user))
        elif not users_written[host.v3_user]:
            said.append("# " + review_line(
                where,
                f"this trap host is sent SNMPv3 notifications as the user "
                f"{host.v3_user}, which is in no group here, and Junos sends "
                f"a user's notifications only where its group's VACM access "
                f"names a notify view; not written: put the user in a group "
                f"on the device, then create the host",
            ))
        else:
            said.append("")
            written.append((
                host.address, host.v3_user, users_written[host.v3_user],
                host.security_level,
            ))
    return said, v3_host_lines(written, _quote_if_needed)


def _quote_if_needed(s: str) -> str:
    """Junos-style quoting: wrap in double quotes only if the string
    contains whitespace or shell-special characters.  Mirrors what
    ``show configuration | display set`` emits natively.

    Returns the input verbatim when no quoting is needed — keeps the
    output clean for the common case of simple hostnames, interface
    names, class names.
    """
    if not s:
        return '""'
    if _QUOTE_NEEDED_RE.search(s):
        escaped = s.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return s


_DHCP_NAME_SAFE_RE = re.compile(r"[^A-Za-z0-9_]")


#: The name of a VLAN's routed interface: ``irb.<id>``, the older
#: ``vlan.<id>``, or another vendor's ``Vlan<id>``.
_VLAN_INTERFACE_RE = re.compile(r"(?:irb\.|vlan\.?)([0-9]{1,4})", re.IGNORECASE)


def _vlan_of(name: str) -> int | None:
    """The VLAN whose routed interface *name* is; None for any other
    interface."""
    matched = _VLAN_INTERFACE_RE.fullmatch(name)
    return int(matched.group(1)) if matched else None


def _address_line(unit: str, family: str, addr: Any) -> str:
    """The line of the address *addr* on *unit* (``set interfaces irb
    unit 10``), with the virtual gateway that stands beside it.

    A gateway that IS the address has no word on the line: Juniper's
    guide to a virtual gateway says that the unit's address and the
    gateway's must be different, and its anycast gateway is the unit's
    ``mac`` (:func:`_gateway_mac_lines`).  Up to 0.8.2 such an address
    was written ``address X/M virtual-gateway-address X``.
    """
    line = f"{unit} family {family} address {addr.ip}/{addr.prefix_length}"
    gateway = addr.virtual_gateway_address
    if gateway and gateway != addr.ip:
        line += f" virtual-gateway-address {gateway}"
    return line


def _primary_line(unit: str, addresses: list[Any]) -> list[str]:
    """The statement that the first of *addresses* is *unit*'s primary
    address, where Junos would take another for it: the numerically
    lowest is the primary one unless one is stated ``primary``
    (:mod:`netcanon.migration._primary_address`)."""
    if len(addresses) < 2 or lowest(addresses) is addresses[0]:
        return []
    first = addresses[0]
    return [f"{unit} family inet address {first.ip}/{first.prefix_length} primary"]


def _gateway_mac_lines(
    unit: str, v4: list[Any], v6: list[Any], switch_mac: str,
    vlan: int | None, in_a_vni: set[int] | None,
) -> list[str]:
    """The MACs of the gateways among the addresses of *unit* (``set
    interfaces irb unit 10``).

    A gateway beside the unit's own address has one MAC a family
    (``virtual-gateway-v4-mac``, ``virtual-gateway-v6-mac``): the first
    its addresses state, or the source switch's.  A gateway that is the
    unit's own address is Juniper's other anycast gateway, the same
    address and the same ``mac`` on that IRB unit of every leaf.

    Args:
        unit: What each line begins with.
        v4: The unit's IPv4 addresses.
        v6: Its IPv6 addresses.
        switch_mac: The MAC of every gateway of the source device that
            states none of its own (``anycast_gateway_mac``).
        vlan: The VLAN whose routed interface *unit* is; None for the
            unit of a port.
        in_a_vni: The VLANs that have a VNI in the output; None where
            the source is Junos, whose gateways need not be asked.

    Returns:
        The lines; a ``# review:`` line for a gateway of either kind
        whose VLAN has no VNI, and for an address that is a gateway
        where the unit is a port's, or where the source states no MAC
        or a second one.
    """
    lines: list[str] = []
    own = [a for a in (*v4, *v6) if a.ip and a.virtual_gateway_address == a.ip]
    where = unit.removeprefix("set interfaces ")
    no_fabric = []
    if (
        vlan is not None and in_a_vni is not None and vlan not in in_a_vni
        and any(a.virtual_gateway_address for a in (*v4, *v6))
    ):
        no_fabric = ["# review: " + review(
            "Juniper describes an anycast gateway (a "
            "`virtual-gateway-address`, or one address and one `mac` on the "
            "IRB units of several switches) for an EVPN-VXLAN fabric, and "
            "the VLAN of this unit has no VNI here; without a fabric, use "
            "VRRP between the switches",
            where,
        )]
    for word, addresses in (
        ("virtual-gateway-v4-mac", v4),
        ("virtual-gateway-v6-mac", [a for a in v6 if a.scope == "global"]),
    ):
        beside = [a for a in addresses if a.virtual_gateway_address != a.ip]
        mac = next((a.virtual_gateway_mac for a in beside if a.virtual_gateway_mac), "")
        if not mac and any(a.virtual_gateway_address for a in beside):
            mac = switch_mac
        if mac:
            lines.append(f"{unit} {word} {mac}")
    if not own:
        return lines + no_fabric
    if vlan is None:
        lines.append("# review: " + review(
            "this address is an anycast gateway, the same on every switch; "
            "Juniper documents one on an IRB unit only, so it is written as "
            "the address of this port and no more",
            where,
        ))
        return lines
    macs = [
        mac for mac in dict.fromkeys(a.virtual_gateway_mac or switch_mac for a in own) if mac
    ]
    lines.extend(f"{unit} mac {mac}" for mac in macs[:1])
    if not macs:
        lines.append("# review: " + review(
            "this address is an anycast gateway, the same on every switch, "
            "and the source states no MAC for it; Juniper asks for the same "
            "`mac <mac>` on this unit of every switch",
            where,
        ))
    elif len(macs) > 1:
        lines.append("# review: " + review(
            "the source states another MAC for a further gateway address of "
            "this unit; `mac` holds one",
            where,
        ))
    return lines + no_fabric


def _vnis_by_vlan(tree: CanonicalIntent) -> tuple[dict[int, int], list[str]]:
    """The VNI each VLAN of the output is bound to, and a review line for
    each VNI of *tree* that is not written.

    Junos binds a VNI to a VLAN (``set vlans <name> vxlan vni``), so a VNI
    that no VLAN of the output holds is not written: a VNI whose VLAN is
    derived (``vlan_derived``: a VyOS ``vxlan`` device with a ``vni`` of
    its own, which states no VLAN, and a VLAN that shares the id is
    another VLAN), and one a source binds to a VLAN it does not declare.

    Returns:
        ``(vni_by_vlan, lines)``.
    """
    declared = {vlan.id for vlan in tree.vlans}
    vni_by_vlan: dict[int, int] = {}
    lines = []
    for v in tree.vxlan_vnis:
        if v.vlan_id in declared and not v.vlan_derived:
            vni_by_vlan[v.vlan_id] = v.vni
            continue
        if v.vlan_derived:
            why = (
                f"VNI {v.vni} is not written: the source states no VLAN for "
                "it (VyOS binds a VNI to a bridge), and Junos binds a VNI to "
                "a VLAN"
            )
        else:
            why = (
                f"VNI {v.vni} is not written: it is bound to VLAN "
                f"{v.vlan_id}, which no VLAN of the output is, and Junos "
                "binds a VNI to a VLAN"
            )
        lines.append("# review: " + review(why))
    return vni_by_vlan, lines


def _dhcp_pools(tree: CanonicalIntent) -> tuple[list[str], list[str]]:
    """The lines of the tree's DHCP pools, and the job's warnings for
    them (:func:`.dhcp_pools.render_pools`).  A pool the groups of the
    output give is not among them (:mod:`.pools_in_groups`)."""
    settled = settle(tree, _dhcp_pool_name)
    return render_pools(
        tree.dhcp_servers, pool_interfaces(tree), settled.names,
        _quote_if_needed, _quote_always,
        bound_elsewhere=settled.bound,
        own_platform=same_platform(tree.source_vendor, "juniper_junos"),
    )


def dhcp_pool_warnings(tree: CanonicalIntent) -> list[str]:
    """One warning for each review line the output has for a DHCP
    pool: one that states one end of its range, that can be given no
    address, or that may not be served."""
    return _dhcp_pools(tree)[1]


def dhcp_pool_notices(tree: CanonicalIntent) -> list[str]:
    """What the job says of the groups' lines that are not written, their
    pool being written outside the group (:mod:`.pools_in_groups`).  Where
    one of them states what is in no output, a review line says it and
    holds the job."""
    settled = settle(tree, _dhcp_pool_name)
    return [f"Junos DHCP pools: {settled.said()}"] if settled.gone and not settled.lost else []


def statements_of_the_groups(tree: CanonicalIntent) -> set[tuple[str, ...]]:
    """The statements of the apply-groups the output of *tree* has, or
    says itself that it does not (:mod:`.pools_in_groups`)."""
    return statements_written(settle(tree, _dhcp_pool_name))


def _dhcp_pool_name(pool: Any, idx: int) -> str:
    """Derive a stable Junos pool / group name from a CanonicalDHCPPool.

    Cluster E.1-B helper.  Junos identifiers must match
    ``[A-Za-z][A-Za-z0-9_-]*``; interface names contain ``/`` and
    ``.`` which are illegal.  Strategy:

    * When ``pool.interface`` is populated, sanitise it
      (``ge-0/0/1.0`` -> ``ge_0_0_1_0``) and prefix with ``pool_``.
      Same iface always yields same name -- byte-identical round-trip.
    * When ``pool.interface`` is empty, fall back to ``pool<idx>``
      where ``idx`` is the pool's position in
      ``tree.dhcp_servers``.  List-position is the only stable
      handle we have without an iface.

    The same name is used for BOTH the ``address-assignment pool``
    body AND the ``dhcp-local-server group`` binding so parse can
    re-link them via equal-name on a same-vendor round-trip.

    Two pools on one interface have one name here;
    :func:`.dhcp_pools.pool_names` gives each its own.
    """
    if pool.interface:
        sanitised = _DHCP_NAME_SAFE_RE.sub("_", pool.interface)
        return f"pool_{sanitised}"
    return f"pool{idx}"


def _quote_always(s: str) -> str:
    """Always-quoted variant for free-text fields (description,
    location, contact, password hash).  Junos tolerates quoted simple
    strings; operators expect quotes around free-text regardless.
    """
    escaped = s.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


#: Each canonical SNMPv3 authentication protocol Junos has, as the
#: statement under ``snmp v3 usm local-engine user <name>`` names it:
#: ``authentication-md5``, ``authentication-sha`` (SHA-1) and, from
#: 21.1R1, ``authentication-sha224`` to ``authentication-sha512``
#: (Juniper, the ``junos-conf-snmp`` YANG module of 21.4R1 and of
#: 24.2R1).  The inverse of the parser's ``_JUNOS_AUTH_MAP``.
_SNMPV3_AUTH = {
    "md5": "authentication-md5",
    "sha": "authentication-sha",
    "sha224": "authentication-sha224",
    "sha256": "authentication-sha256",
    "sha384": "authentication-sha384",
    "sha512": "authentication-sha512",
}

#: Each canonical SNMPv3 privacy protocol Junos has: ``privacy-des``
#: (deprecated in 24.2), ``privacy-3des``, ``privacy-aes128`` and, from
#: 24.2R1 and on the platforms Juniper lists for it, ``privacy-aes256``
#: (the same modules).  Neither module has an AES-192.  The parser still
#: reads ``privacy-aes192``, which releases up to 0.8.2 wrote.
_SNMPV3_PRIV = {
    "des": "privacy-des",
    "3des": "privacy-3des",
    "aes": "privacy-aes128",        # canonical "aes" → aes128
    "aes128": "privacy-aes128",
    "aes256": "privacy-aes256",
}


def refuses_snmpv3_user(user, source_vendor: str) -> bool:
    """Whether an SNMPv3 user is written as a review line in place of
    the user, because a key of it cannot be used on Junos
    (:mod:`netcanon.migration._usm_keys`).

    The renderer asks it, and the codec's
    :meth:`~netcanon.migration.codecs.base.CodecBase.refuses_snmpv3_user`
    asks it of the same tree for the job's warning.
    """
    return bool(user.auth_protocol or user.priv_protocol) and not user_usm_is_migratable(
        user, source_vendor, "juniper_junos",
    )


def takes_password(hashed: str) -> bool:
    """Whether a local user's password is written for Junos as the tree
    holds it: Junos's own (``junos:``), one the shared policy lets
    through (:func:`is_migratable`), or an md5crypt one under any tag
    (:func:`_is_md5crypt_tagged`).

    The renderer asks it, and the codec's
    :meth:`~netcanon.migration.codecs.base.CodecBase.takes_password`
    asks it of the same tree for the job's warning.
    """
    return (
        hashed.startswith("junos:")
        or is_migratable(hashed, "juniper_junos")
        or _is_md5crypt_tagged(hashed)
    )
