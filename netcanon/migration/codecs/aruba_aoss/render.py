"""
Aruba AOS-S renderer — canonical tree to ``show running-config`` text.

Extracted from ``codec.py`` during the parse/render split per the
``codecs/README.md`` split-codec convention.  Public function
(consumed by ``codec.py::ArubaAOSSCodec.render()``):

* :func:`render_intent` — one-shot render: ``CanonicalIntent`` in,
  AOS-S CLI string out.

Emission order mirrors what AOS-S's own ``show running-config`` puts
on the wire so device round-trips diff cleanly: hostname, DNS, SNTP,
SNMP, RADIUS, local users, LAG trunks,
VLAN stanzas (with absorbed SVI L3, a ``dhcp-server`` line in a VLAN
that serves a pool, + nested **VRRP groups** — a
global ``router vrrp / ipv4 enable / exit`` then ``vrrp vrid N / owner|backup /
virtual-ip-address X / priority / enable / exit`` inside the VLAN stanza),
physical interface stanzas (none for a port that would say ``enable``
alone and that a VLAN's list or a ``trunk`` line of the output gives
back when it is read: the device prints none either), static routes /
default-gateway, then the DHCP server's pools and ``dhcp-server
enable`` (:mod:`.dhcp_pools`).
Non-``vrrp``
modes (HSRP / CARP) emit review comments and skip.

By HPE's own sentences an AOS-S port is in the default VLAN (VID 1)
until it is removed from it, and a new trunk group is placed in it.
So a name the output tags in some VLAN, lists ``untagged`` in none
and names on no line of VLAN 1 -- a port or a group that carries no
VLAN untagged -- is taken out of VLAN 1 by a ``no untagged`` line in
VLAN 1's stanza, after its ``name`` line and before its lists, as
HPE's examples from 15.14 on print it (:func:`_out_of_vlan_1`).  A
trunk that carries VLAN 1 tagged in a
tree with no VLAN 1 record (a trunk of every VLAN) is written
``tagged`` there; that tree is written a ``vlan 1`` stanza with no
``name`` line, first among the VLANs, where it needs one.  A name on
no VLAN line at all -- a trunk that carries nothing -- has no AOS-S
form: its stanza says so in a ``; review:`` line, which holds the job
(:func:`_trunks_of_no_vlan`).

A trunk whose native VLAN its allowed list does not hold states that
VLAN and, in the tree, does not carry it (``trunk_untagged_vlan``):
no VLAN lists the port ``untagged``, so no ``untagged`` line is
written for it.  So the VLAN's stanza carries one ``; review:`` line
for each such name (:data:`_NATIVE_NOT_CARRIED_REVIEW`), which the
parser passes over like any comment.  The line says what the output
does with the name where ``no untagged`` takes it out of VLAN 1, and
otherwise what HPE's sentences say: for a port, that it remains in
the default VLAN until it is removed; for a trunk group or a port
that is in one, that a new group is placed in the default VLAN and a
static one is configured as a port is.

Internal helper re-exported from ``codec.py`` for tests that pin the
renderer's port-range compression contract:

* :func:`_format_port_list` — flat port list -> AOS-S range syntax,
  collapses contiguous numeric runs (``["1","2","3"] -> "1-3"``).
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any

from ..._bonds import ACTIVE_BACKUP, active_backup_review
from ..._one_value import breaks_its_quotes, left_out, one_value_tree
from ..._radius_secrets import (
    AOSS_ENVELOPE,
    radius_secret_is_migratable,
    unwrap_native_secret,
)
from ..._radius_secrets import (
    format_review_comment as format_radius_review_comment,
)
from ..._said import review, review_line
from ..._time_zones import time_timezone_lines
from ..._usm_keys import protocols_lacked, unstated_cipher, user_usm_is_migratable, user_usm_kind
from ...canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalSNMPv3User,
    is_discard_hop,
)
from ...canonical.port_names import collect_port_names
from ...canonical.transforms import (
    _natural_port_sort_key,
    synthesize_svis_from_vlan_l3,
    trunk_untagged_vlan,
)
from ...limits import ticked
from .._dhcp_pools import OwnAddresses
from .._helpers import (
    V3_NO_ACCESS,
    a_mode_not_written,
    anycast_said,
    client_beside_an_address,
    has_a_global_ipv6,
    ipv6_client_beside_an_address,
    ipv6_client_by_name,
    link_local_length_reviews,
    mode_not_written_review,
    no_trap_community,
    static_ipv6_by_name,
)
from .._routed_ports import said_routed
from ..base import RenderError
from .accounts import account_lines
from .dhcp_pools import Rendered, Stanza, render_pools
from .management_plane import management_lines
from .parse import _lists_read_from, _members_read_from
from .port_names import one_spelling, trunk_number
from .snmp_v3_traps import v3_trap_lines
from .vlan_interfaces import prepare as prepare_vlan_interfaces
from .vlan_interfaces import vlan_id_of_name

# ---------------------------------------------------------------------------
# Render-only constants and helpers
# ---------------------------------------------------------------------------


_MODE_TO_AOS_TRUNK_TYPE = {
    "active": "lacp",
    "passive": "lacp",    # AOS-S doesn't distinguish active/passive at this layer
    "static": "trunk",
    # No active-backup bond on AOS-S: a static trunk, with a review line
    # (netcanon.migration._bonds).
    ACTIVE_BACKUP: "trunk",
}


#: AOS-S native physical / logical port-name shapes.  Used by the
#: foreign-port-stub elision path (Finding 8 in
#: ``user_smoke_findings.md``).  Names that do NOT match this shape
#: are foreign-vendor source-port leftovers (``igc0`` from OPNsense,
#: ``ge-0/0/0`` from Junos, ``eth0`` from Linux-style sources) — they
#: get elided when the canonical iface has no body content beyond the
#: default ``enabled=True``.  Mirrors the Junos tiered-elision policy
#: from ``juniper_junos/render.py::_IS_JUNOS_PHYSICAL_PORT_RE``.
#:
#: AOS-S native shapes covered (matches what the codec's own
#: :func:`port_names.format_port_identity` emits):
#:
#: * Bare port number — ``24`` (standalone switch).
#: * Stacked port — ``1/24`` (VSF stack member 1, port 24).
#: * Letter-slot uplink — ``1/A1`` (uplink module on chassis).
#: * Loopback — ``loopback0`` through ``loopback7``.
#: * VLAN SVI bare name — ``vlanN`` (rare on AOS-S since L3 absorbs
#:   into the ``vlan N`` block, but tolerate for robustness).
#: * OOBM — ``oobm`` (the dedicated mgmt sentinel).
#: * Trunk — ``trk1`` / ``Trk1`` (LAG names).
_IS_AOS_PHYSICAL_PORT_RE = re.compile(
    r"^(?:"
    r"\d+"                       # bare port: 24
    r"|\d+/\d+"                  # stacked: 1/24
    r"|\d+/[A-Za-z]\d+"          # letter-slot uplink: 1/A1
    r"|loopback\d+"              # loopback: loopback1
    r"|vlan\d+"                  # vlan SVI: vlan10 (rare on AOS-S)
    r"|oobm"                     # OOBM management
    r"|[Tt][Rr][Kk]\d+"          # LAG: trk1 / Trk1, in any letter case
    r")$"
)


def _esc(value: str) -> str:
    """Escape a free-text value for an AOS-Switch ``"..."`` literal.

    AOS-S (ProVision) uses ``\\`` as the in-quote escape introducer — an
    embedded double-quote must be written ``\\"`` (per HPE's variable-file
    docs) or the value terminates the literal early.  A literal backslash
    is doubled first so the pair round-trips.  Reversed on the parse side
    by :func:`~netcanon.migration.codecs.aruba_aoss.parse._unquote`.
    Backslash first, then quote (order matters); a no-op for the common
    quote-free / backslash-free case."""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _has_renderable_body(iface: Any) -> bool:
    """Return True when *iface* has any content worth emitting.

    Foreign-vendor source-port stubs (``igc0`` from OPNsense, ``eth0``
    from Linux-style sources) often appear in the canonical tree with
    only the default ``enabled=True`` flag — no description, no IPs,
    no MTU override, no L2 config.  These add noise to the AOS-S
    output without conveying any operator-actionable state.

    "Body" here = description, ipv4/ipv6 addresses, an IPv4 DHCP client
    (which the stanza says is not written), MTU non-default,
    explicitly disabled, switchport mode set, voice/access/trunk
    VLAN bindings, or LAG membership.  ``enabled=True`` alone (the
    default) is NOT body — it's the implicit admin-up state.

    Mirrors the Junos tiered-elision rule from
    ``juniper_junos/render.py``.
    """
    if iface.description:
        return True
    if iface.ipv4_addresses or iface.ipv6_addresses:
        return True
    if iface.dhcp_client or iface.dhcp_client_v6 in IPV6_CLIENT_LINES:
        return True
    if iface.mtu is not None:
        return True
    if not iface.enabled:
        return True
    if iface.switchport_mode is not None:
        return True
    if iface.access_vlan is not None:
        return True
    if iface.trunk_allowed_vlans:
        return True
    if iface.trunk_native_vlan is not None:
        return True
    if iface.voice_vlan is not None:
        return True
    return bool(iface.lag_member_of)


#: The most trunks an AOS-S switch has: 144 trunk groups on a 3810M, by
#: HPE's guides.  A 2930F has 60 (``trk1`` to ``trk60``), and a tree
#: does not say which model it is written for, so a number from 61 to
#: 144 is written as it is.
_MOST_TRUNKS = 144


def _number_of_a_trunk(digits: str) -> int | None:
    """*digits* as the number of an AOS-S trunk; ``None`` where there
    is no trunk of that number.  The digits are a pasted config's: a
    run longer than the highest number's is not made a number."""
    digits = digits.lstrip("0")
    if not digits or len(digits) > len(str(_MOST_TRUNKS)):
        return None
    return int(digits) if int(digits) <= _MOST_TRUNKS else None


def _trunk_names(tree: CanonicalIntent) -> dict[str, str | None]:
    """The ``trk<N>`` of each LAG of *tree* that has ports, by the name
    the tree gives it; ``None`` for a LAG that no number is left for.

    No two LAGs are given one number.  A LAG named ``trk<N>``, in any
    letter case, is that one where AOS-S has such a trunk, and always
    in a config an AOS-S switch wrote: two called ``trk1`` and ``Trk1``
    are one name here, which the job lists as a name two LAGs came to
    (``fused_ports``).  Then a LAG whose name ends in digits
    (``bond1``, ``Port-channel1``) takes that number, the first of two
    that end in the same one, where it is free: nothing of the tree is
    called by it.  Only then does each other LAG take the lowest free
    number.  Given each on its own, a name with no digits was ``trk1``
    beside a ``LAG1`` that was ``trk1`` too: one trunk of the ports of
    two.
    """
    names = list(dict.fromkeys(lag.name for lag in tree.lags if lag.members))
    own = {name: digits for name in names if (digits := trunk_number(name)) is not None}
    trunks: dict[str, str | None] = {
        name: f"trk{digits}" for name, digits in own.items()
        if tree.source_vendor == "aruba_aoss" or digits == str(_number_of_a_trunk(digits))
    }
    taken = {
        _number_of_a_trunk(trunk_number(name) or "") for name in ticked(collect_port_names(tree))
    }
    for name in ticked(names):
        # ``(?<!\d)``: see the note in arista_eos/port_names.py.
        ending = re.search(r"(?<!\d)(\d+)$", name)
        number = _number_of_a_trunk(ending.group(1)) if ending else None
        if name not in trunks and number is not None and number not in taken:
            trunks[name] = f"trk{number}"
            taken.add(number)
    free = iter([n for n in range(1, _MOST_TRUNKS + 1) if n not in taken])
    for name in ticked(names):
        if name not in trunks:
            number = next(free, None)
            trunks[name] = None if number is None else f"trk{number}"
    return trunks


def _trunks_by_another_name(
    tree: CanonicalIntent, trunks: dict[str, str | None], stanzas: list[Any],
) -> list[str]:
    """What is said of each LAG whose trunk is not called by the LAG's
    name, where a VLAN's list or an ``interface`` stanza of the output
    (one of *stanzas*) has it by that name; and of each LAG called by
    the number of a trunk AOS-S does not have, wherever it is named."""
    others = {
        name: trunk for name, trunk in trunks.items()
        if trunk is not None and one_spelling(name) != trunk
    }
    if not others:
        return []
    named = {iface.name for iface in ticked(stanzas)}
    for vlan in ticked(tree.vlans):
        named.update(vlan.untagged_ports, vlan.tagged_ports)
    said = []
    for name, trunk in others.items():
        old, new = _as_the_device_writes(name), _as_the_device_writes(trunk)
        moves = f"an entry in the port map from the name the LAG has in the source to {new} moves them"
        digits = trunk_number(name)
        if digits is not None and _number_of_a_trunk(digits) is None:
            said.append(
                f"the LAG {old} is written as {trunk}, since AOS-S numbers a trunk "
                f"from 1 to {_MOST_TRUNKS}: where other lines of this output have it "
                f"as {old}, {moves}"
            )
        elif name in named:
            said.append(
                f"the LAG {old} is written as {trunk}, and other lines of this output "
                f"have it as {old}, which is no trunk on AOS-S: {moves}"
            )
    return said


def _as_the_device_writes(name: str) -> str:
    """A port name in the form AOS-S prints it outside a ``trunk`` line.

    The device writes a LAG ``trk1`` on its ``trunk`` line and ``Trk1``
    everywhere else -- a VLAN's port list, the LAG's own ``interface``
    stanza.  The parsed tree has one name for it (``trk1``); this is
    the other form, for those other places.  A trunk's name in any
    other letter case comes back in the device's form too; any name
    that is not a trunk's is returned as it is.
    """
    number = trunk_number(name)
    return name if number is None else f"Trk{number}"


#: A loopback as a parsed tree names it: ``loopback1`` (this codec's
#: parser), ``Loopback0`` (IOS-XE, EOS, IOS XR), ``loopback 0``
#: (AOS-CX).
_LOOPBACK_NAME_RE = re.compile(r"loopback ?(\d+)", re.IGNORECASE)


def _stanza_name(name: str) -> str:
    """The name the ``interface`` line of *name*'s stanza gives it.

    A loopback's is ``loopback <N>``, with a space: HPE gives the
    command as ``interface loopback <0-7>``, and the switch prints it
    so.  Any other name is :func:`_as_the_device_writes`'s.  (Only a
    stanza's header has the space: a name with one in it would not
    stand in a port list.)
    """
    loopback = _LOOPBACK_NAME_RE.fullmatch(name)
    if loopback:
        return f"loopback {loopback.group(1)}"
    return _as_the_device_writes(name)


def _a_disabled_loopback(iface: Any) -> str | None:
    """The sentence that refuses *iface*, a loopback the tree holds
    disabled, or None for one that is up.

    No HPE guide read gives an AOS-S loopback a way to be down: its
    ``lo-<N>`` context is shown taking addresses and ``ip ospf`` (HP
    ProCurve Management and Configuration Guide, "Configuring a
    loopback interface"), and this renderer has never written
    ``enable`` or ``disable`` there.  Written, a loopback the source
    holds down would be up, and its addresses with it; it is not
    written, and the output says so where its stanza would be.
    """
    if iface.enabled:
        return None
    return (
        f"interface {iface.name} is disabled, and no AOS-S form is known "
        f"for a loopback that is down; not written"
    )


def _loopback_addresses(iface: Any) -> tuple[list[str], list[str]]:
    """The address lines of a loopback's stanza, and a warning for each
    address written otherwise than the tree holds it.

    HPE: "when you configure an IP address for a loopback interface,
    you do not specify a network mask".  The address is a host address
    (255.255.255.255), and the switch prints it with no mask
    (``ip address 10.1.1.1``).  An IPv6 address on a loopback is given
    with no prefix either.  An address the tree holds with a shorter
    prefix is written as the host address it is on the switch, under a
    review line that says what it was; so is a link-local address of
    another length than the 64 bits AOS-S gives it.
    """
    lines: list[str] = []
    warnings: list[str] = []

    def host(ip: str, prefix: int, full: int) -> None:
        if prefix != full:
            said = (
                f"{ip}/{prefix} is written as a host address: an AOS-S "
                f"loopback takes no mask"
            )
            lines.append(f"   ; review: {said}")
            warnings.append(f"{iface.name}: {said}")

    for addr in iface.ipv4_addresses:
        host(addr.ip, addr.prefix_length, 32)
        lines.append(f"   ip address {addr.ip}")
    for v6 in iface.ipv6_addresses:
        if v6.scope == "link-local":
            if v6.prefix_length != 64:
                said = (
                    f"{v6.ip}/{v6.prefix_length} link-local is written with no "
                    f"prefix length: an AOS-S loopback address has none"
                )
                lines.append(f"   ; review: {said}")
                warnings.append(f"{iface.name}: {said}")
            lines.append("   " + _ipv6_address_line(v6))
            continue
        host(v6.ip, v6.prefix_length, 128)
        lines.append(f"   ipv6 address {v6.ip}")
    # An address that is its own anycast gateway is written as this
    # switch's own, so it is said (:func:`.._helpers.anycast_said`).
    lines.extend(
        f"   ; review: {said}"
        for said in anycast_said(
            [*iface.ipv4_addresses, *iface.ipv6_addresses], f"interface {iface.name}",
        )
    )
    return lines, warnings


def _lag_mode_to_aos_type(mode: str) -> str:
    """Canonical LAG mode -> AOS-S ``trunk`` line's type field."""
    return _MODE_TO_AOS_TRUNK_TYPE.get(mode, "lacp")


#: AOS-S native port-name shapes that are safe to collapse into a
#: ``prefix<lo>-prefix<hi>`` range token.  These mirror the parse-
#: side ``_AOS_PORT_SHAPE_RE`` (in :mod:`.parse`) — only forms the
#: AOS-S range syntax can legitimately express get folded.  Foreign-
#: vendor names like ``ae0`` / ``ae1`` (Junos LAG) used to collapse
#: into ``ae0-ae1``, which is not valid AOS-S and shredded back into
#: ``["ae", "0", "1"]`` on parse-back; the bracketing prefix here
#: keeps those names verbatim.
_AOS_RANGEABLE_PREFIXES: set[str] = set()  # populated lazily; see below


def _is_collapsible_aos_prefix(prefix: str) -> bool:
    """Decide whether ``prefix<digits>`` is a valid AOS-S port name.

    AOS-S accepts these prefix shapes (per :mod:`.port_names`):

      * empty                 -- bare numeric (``24``)
      * single-letter A-Z     -- letter-prefix uplink (``A1``)
      * ``<digit>/``          -- stacked plain (``1/24``)
      * ``<digit>/<letter>``  -- stacked letter-slot (``1/A1``)
      * ``Trk`` / ``trk``     -- LAG

    Anything else (Junos ``ae``, ``et-``, ``xe-``; Cisco
    ``GigabitEthernet``; Arista ``Ethernet``; etc.) is a foreign-
    vendor name that must NOT be range-collapsed because the AOS-S
    parser would shred ``ae0-ae1`` into ``["ae0", "ae1"]`` (or
    worse) on parse-back.
    """
    if prefix == "":
        return True
    if re.match(r"^[A-Za-z]$", prefix):
        return True
    if re.match(r"^\d+/[A-Za-z]?$", prefix):
        return True
    return prefix.lower() == "trk"


def _is_a_port_of_the_device(name: str) -> bool:
    """Whether *name* has one of the forms AOS-S gives a port or a LAG
    -- ``24``, ``A1``, ``1/24``, ``1/A1``, ``Trk1``.

    What the device does with a port that has no setting of its own
    -- print no stanza for it -- is known of its own ports, and is
    followed for those names only.  Whether a line of the output
    gives such a name back is another question (``01`` has the form,
    and a list writes it ``1``): :func:`_given_back` answers it.
    """
    stem = name.rstrip("0123456789")
    return stem != name and _is_collapsible_aos_prefix(stem)


def _given_back(read: list[str], written: list[str]) -> list[str]:
    """The ports of one line of the output that the parser gives back.

    *written* are the ports a ``trunk`` line or a VLAN's ``untagged``
    / ``tagged`` line was written for; *read* is what the parser's own
    reader makes of that line where it stands
    (:func:`~.parse._members_read_from`,
    :func:`~.parse._lists_read_from`).  The line counts for its ports
    only if every one of them comes back as itself, under the name the
    parsed tree has for it, and for none of them otherwise: a
    ``trunk`` line with a space in a member's name is not read at all,
    ``01`` is written ``1`` and comes back as another port, and a name
    with a hyphen in it can come back as a range.

    A LAG comes back from a VLAN's list and not from its own ``trunk``
    line: that line is written for its members, and the parser makes
    a record for a member, not for the LAG.
    """
    want = list(dict.fromkeys(one_spelling(port) for port in written))
    return want if read == want else []


def _format_port_list(ports: list[str]) -> str:
    """Render a flat port list back into AOS-S range syntax.

    Contiguous numeric ports with the same AOS-S-native prefix
    collapse into ``prefix<lo>-prefix<hi>``: ``1-4``, ``A1-A4``, and
    on a stack ``1/1-1/24`` and ``1/A1-1/A4``, the forms the parser
    expands.  A stacked name whose port number has a leading zero is
    written as it is: a range would write it without the zero, which
    is another port.  Non-contiguous ports
    or ports whose prefix isn't a recognised AOS-S native shape are
    comma-joined verbatim — this guards foreign-vendor port names
    (Junos ``ae0``, ``xe-0/0/0``, Cisco ``GigabitEthernet1``) that
    leak through cross-vendor renders, since AOS-S range syntax
    cannot express them and the parse-side would shred any malformed
    range back into incoherent pieces.
    """
    if not ports:
        return ""
    ports = [_as_the_device_writes(p) for p in ports]
    # Group by prefix preserving order.  Only ports that match the
    # ``(<member>/)?<alpha>*<digits>$`` shape are eligible for range
    # collapse; anything else (containing ``-``, ``.``, a second
    # ``/``, etc.) bypasses the collapse logic and emits verbatim.
    groups: list[tuple[str, list[int]]] = []
    for p in ports:
        m = re.match(r"^((?:\d+/)?[A-Za-z]*)(\d+)$", p)
        if not m or ("/" in m.group(1) and m.group(2) != str(int(m.group(2)))):
            groups.append((p, []))  # non-numeric port — keep as-is
            continue
        prefix, num = m.group(1), int(m.group(2))
        if not _is_collapsible_aos_prefix(prefix):
            # Foreign-vendor name (Junos ``ae0``, ``bond1``, etc.).
            # Emit verbatim — never collapse into a range token that
            # the AOS-S parser would mis-interpret.
            groups.append((p, []))
            continue
        if groups and groups[-1][0] == prefix and groups[-1][1]:
            groups[-1][1].append(num)
        else:
            groups.append((prefix, [num]))

    parts: list[str] = []
    for prefix, nums in groups:
        if not nums:
            parts.append(prefix)
            continue
        # Find runs of consecutive integers.
        run_start = nums[0]
        prev = nums[0]
        run: list[int] = [nums[0]]
        def flush(start: int, end: int, prefix: str) -> str:
            if start == end:
                return f"{prefix}{start}"
            return f"{prefix}{start}-{prefix}{end}"
        for n in nums[1:]:
            if n == prev + 1:
                run.append(n)
                prev = n
            else:
                parts.append(flush(run_start, prev, prefix))
                run_start = n
                prev = n
                run = [n]
        parts.append(flush(run_start, prev, prefix))
    return ",".join(parts)


#: Written in a VLAN's stanza for a trunk that states the VLAN as its
#: native VLAN and leaves it out of its allowed list.  ``{native}``
#: is the id the OUTPUT has for that VLAN -- a VLAN map can have
#: renumbered it -- so the line does not call it the source's.  What
#: the list leaves out is a fact of the text the trunk was read
#: from; what the source switch does with such a VLAN is not said
#: here, because not every vendor says it.  ``{switch}`` is what the
#: output does with the name, or what an AOS-S switch does with it
#: when no line makes it untagged, in one of the three forms below.
_NATIVE_NOT_CARRIED_REVIEW = (
    "; review: port {port} -- native VLAN {native} is stated for this "
    "trunk and its allowed list leaves it out, so no untagged line is "
    "written for this port{switch} -- check what this port is to "
    "carry untagged"
)

#: Said in a VLAN stanza (or ``oobm``) whose interface has a static
#: IPv4 address and takes one from a DHCP server as well: the static
#: address is written, and the client is not.
_DHCP_BESIDE_AN_ADDRESS = client_beside_an_address("ip address dhcp-bootp")

#: Said in the stanza of an interface that is not a VLAN's and takes
#: its address from a DHCP server: AOS-S takes one in a VLAN or in
#: ``oobm``, not on a port.
_DHCP_NOT_IN_A_VLAN = (
    "the source takes an address for this interface from a DHCP server; "
    "AOS-S takes one in a VLAN (`ip address dhcp-bootp`) or in oobm, so "
    "it is not written -- put the address in a VLAN"
)

#: AOS-S's line for each IPv6 client it has one for, by
#: ``dhcp_client_v6``: both are commands of a VLAN's context (HPE's IPv6
#: guides for AOS-S 16.08 to 16.11, read as search excerpts).
IPV6_CLIENT_LINES = {
    "dhcp6": "ipv6 address dhcp full",
    "slaac": "ipv6 address autoconfig",
}


def _ipv6_client_lines(iface: Any, where: str) -> list[str]:
    """The line of the IPv6 client of *iface* in the stanza *where*, or
    beside a static global address the review line in its place: HPE's
    guides show a client beside a link-local address, and none beside a
    global one.  A client AOS-S has no line for is the pipeline's to say
    (``ArubaAOSSCodec.clients_left_out``)."""
    form = IPV6_CLIENT_LINES.get(iface.dhcp_client_v6)
    if form is None:
        return []
    if has_a_global_ipv6(iface.ipv6_addresses):
        return ["   ; review: " + review(
            ipv6_client_beside_an_address(iface.dhcp_client_v6, form), where,
        )]
    return [f"   {form}"]


def _ipv6_client_not_in_a_vlan(client: str) -> str:
    """What the stanza of an interface that is not a VLAN's says of the
    IPv6 *client* it is."""
    how = "a DHCP server" if client == "dhcp6" else "a router's advertisements"
    return (
        f"the source takes an IPv6 address for this interface from {how}; AOS-S "
        f"takes one in a VLAN (`{IPV6_CLIENT_LINES[client]}`), so it is not "
        "written -- put it in a VLAN"
    )

#: Said in ``oobm`` where the management port has a static global IPv6
#: address beside its client: the address is a comment line there.
_OOBM_CLIENT_AND_AN_ADDRESS = (
    "the source takes an IPv6 address for the management port from a DHCP "
    "server and states one as well; neither is written, so the port has no "
    "IPv6 address here -- choose one and enter it by hand"
)

#: Said in ``oobm`` for a management port the source has shut down.  An
#: older HP switch has ``disable`` in the context; no guide or printout
#: of an AOS-S switch read here shows it, so it is not written.
_OOBM_SHUT_ON_THE_SOURCE = (
    "the source has this management port shut down, and here it is in "
    "service: no line that shuts `oobm` was found in what was read of "
    "AOS-S -- shut it on the switch if it is to stay so"
)


#: For a name the output takes out of VLAN 1 (:func:`_out_of_vlan_1`):
#: what the output does, and no more.
_TAKEN_OUT_OF_VLAN_1 = " and it is taken out of the default VLAN"

#: For a port no line takes out of VLAN 1: what HPE's two sentences
#: say, and no more.  "In the factory default configuration, all
#: ports are assigned to the default VLAN (DEFAULT_VLAN; VID=1)." and
#: "Any ports not specifically removed from the default VLAN remain
#: in the DEFAULT_VLAN, regardless of other port assignments."
#: Neither says tagged or untagged, and so neither does the line.
_A_PORT_STAYS_IN_VLAN_1 = (
    "; in the factory default configuration an AOS-S port is in the "
    "default VLAN (VID 1), and it remains there until it is removed"
)

#: For a trunk group (``Trk<n>``) and for a port that is in one, that
#: no line takes out of VLAN 1.  HPE, in the 2530, 2930F/M and
#: 3810/5400R management guides: "Creating a new trunk automatically
#: places the trunk in the DEFAULT_VLAN, regardless of whether the
#: ports in the trunk were in another VLAN.", "You can configure a
#: static trunk in the same way that you configure a port for
#: membership in any VLAN." and, of the ports of a trunk, "configuration
#: for all ports in a trunk is done at the trunk level".  The groups
#: this renderer writes are static ones (``trunk <ports> trk<n>
#: lacp`` or ``trunk``; HPE: "TrkX (Static)"), so HPE's limit for a
#: dynamic LACP trunk does not bear on them.
_A_GROUP_STAYS_IN_VLAN_1 = (
    "; a new AOS-S trunk group is placed in the default VLAN (VID 1), "
    "a static one is configured for VLAN membership as a port is, and "
    "the VLANs of a port that is in one are the group's"
)


def _native_not_carried_line(
    port: str, native: int, grouped: bool, taken_out: bool = False,
) -> str:
    """:data:`_NATIVE_NOT_CARRIED_REVIEW` for one name of
    :func:`_natives_not_carried`: in the form for a name the output
    takes out of VLAN 1 (*taken_out*), and otherwise in the form for a
    trunk group or a port of one (*grouped*) or in the form for a
    port."""
    if taken_out:
        switch = _TAKEN_OUT_OF_VLAN_1
    else:
        switch = _A_GROUP_STAYS_IN_VLAN_1 if grouped else _A_PORT_STAYS_IN_VLAN_1
    return _NATIVE_NOT_CARRIED_REVIEW.format(port=port, native=native, switch=switch)


def _trunks_of_no_vlan(
    tree: CanonicalIntent, on_vlan_1: set[str],
) -> set[str]:
    """The trunks that carry no VLAN, by name (one spelling each,
    :func:`.port_names.one_spelling`): the list is empty -- the source
    states that, or a VLAN map dropped each VLAN of it; a trunk that
    states no list has its platform's list in the tree -- and no line of
    the output's VLANs names it (*on_vlan_1* are the names its VLAN 1
    lines name).

    AOS-S has no form for one (HPE: "a port must always be a tagged or
    untagged member of at least one port-based VLAN."): the port stays
    in the DEFAULT_VLAN, open where the source had it closed.

    A port of a trunk group the tree has an interface for is not among
    them: its VLANs are the group's, whose own stanza says it where the
    group carries none.
    """
    named = on_vlan_1 | {
        one_spelling(port)
        for vlan in tree.vlans for port in (*vlan.tagged_ports, *vlan.untagged_ports)
    }
    found = {
        one_spelling(iface.name) for iface in tree.interfaces
        if iface.switchport_mode == "trunk" and not iface.trunk_allowed_vlans
    } - named
    records = {one_spelling(iface.name) for iface in tree.interfaces}
    return found - {
        one_spelling(port)
        for lag in tree.lags if one_spelling(lag.name) in records
        for port in lag.members
    }


def _routed_in_no_vlan(tree: CanonicalIntent, on_vlan_1: set[str]) -> set[str]:
    """The ports the source says are routed (``no switchport``, or an
    IPv6 client and no other address), by name (one spelling each), that
    no line of the output's VLANs names and that are in no trunk group:
    the source has them in no VLAN, and AOS-S has no form for that
    (:func:`_trunks_of_no_vlan`).

    Not one with an address, whose own review line says that it has to
    go into a VLAN and that the port is to be untagged in it.
    """
    said = said_routed(
        tree.interfaces, _is_a_port_of_the_device, by_an_ipv6_client=True,
    )
    if not said:
        return set()
    named = on_vlan_1 | {
        one_spelling(port)
        for vlan in tree.vlans for port in (*vlan.tagged_ports, *vlan.untagged_ports)
    } | {one_spelling(port) for lag in tree.lags for port in lag.members}
    return {
        one_spelling(iface.name) for iface in tree.interfaces
        if iface.name.lower() in said and not (
            iface.ipv4_addresses or iface.ipv6_addresses or iface.dhcp_client
        )
    } - named


def _routed_in_no_vlan_line(iface: CanonicalInterface) -> str:
    """What the stanza of a port of :func:`_routed_in_no_vlan` says.  A
    port that is up is open in the default VLAN, which holds the job.
    One that is shut is not, and the comment says what to do before it
    is enabled."""
    if not iface.enabled:
        return (
            "   ; the source has this port in no VLAN: put it in the VLAN "
            "it is to be in before it is enabled"
        )
    return "   ; review: " + review(
        _of_no_vlan(
            trunk_number(iface.name) is not None,
            "the source says that this port is routed, in no VLAN",
        ),
        f"interface {_stanza_name(iface.name)}",
    )


def _of_no_vlan(group: bool, what: str = "this trunk carries no VLAN") -> str:
    """What the stanza of a trunk of :func:`_trunks_of_no_vlan` says:
    *what* the source has, and what AOS-S does with the port, or with
    the trunk group (*group*), in HPE's words
    (:data:`_A_PORT_STAYS_IN_VLAN_1`).  No page of HPE's
    read for this shows ``disable`` on a trunk group, so for one the
    line speaks of its ports."""
    stays, shut = (
        ("a new trunk group is placed in the default VLAN (VID 1)", "its ports") if group
        else ("the port remains in the default VLAN (VID 1)", "it")
    )
    return (
        f"{what}, and AOS-S has no form for that: "
        f"{stays} -- put it in the VLAN it is to be in, or disable {shut}"
    )


def _out_of_vlan_1(tree: CanonicalIntent, on_vlan_1: set[str]) -> list[str]:
    """The names the ``no untagged`` line of the output's ``vlan 1``
    stanza is written for: each name the output lists ``tagged`` in
    some VLAN, lists ``untagged`` in none, and does not name on a line
    of VLAN 1.

    By HPE's sentence "Any ports not specifically removed from the
    default VLAN remain in the DEFAULT_VLAN, regardless of other port
    assignments.", a name no line takes out of VLAN 1 stays in it --
    an untagged VLAN on a port the tree gives none.  In every full
    config HPE's 16.09-16.11 guides print, each port is on one line of
    ``vlan 1``, its
    ``no untagged`` line among them.  It is asked of the tree's member
    lists, which the stanzas are written from: a fact about the
    OUTPUT, not a reading of one interface's fields.  *on_vlan_1* are
    the names the output's VLAN 1 lines name besides (one spelling
    each, :func:`.port_names.one_spelling`).

    A name on no VLAN line at all is not among them: AOS-S has no form
    for a port that is a member of no VLAN (:func:`_trunks_of_no_vlan`).

    Each name is in the spelling of the tagged line that names it
    first, once, in port order.
    """
    untagged = {one_spelling(port) for vlan in tree.vlans for port in vlan.untagged_ports}
    found: dict[str, str] = {}
    for vlan in tree.vlans:
        for port in vlan.tagged_ports:
            name = one_spelling(port)
            if name not in untagged and name not in on_vlan_1:
                found.setdefault(name, port)
    return [found[name] for name in sorted(found, key=_natural_port_sort_key)]


def _tagged_in_vlan_1(tree: CanonicalIntent) -> list[str]:
    """For a tree with no VLAN 1 record: the trunks that carry VLAN 1
    TAGGED -- the list holds it, and the untagged VLAN
    (``trunk_untagged_vlan``) is not it.  Each trunk record by its own
    name, as the other VLANs' lines name it: a LAG by its group name,
    and a member port that states the trunk lines under its own name
    by that name as well; once, in port order.

    Such a trunk has no VLAN 1 to be stamped onto (a trunk of every
    VLAN is put on the VLANs a tree declares, and makes no record),
    and with no line for it would stay in the DEFAULT_VLAN, by HPE's
    sentence, as a port that is in it untagged by default.  A member
    left off this line would be named on VLAN 1's ``no untagged`` line
    instead (:func:`_out_of_vlan_1`), taken out of a VLAN its own
    record carries.
    """
    found: dict[str, str] = {}
    for iface in tree.interfaces:
        if iface.switchport_mode != "trunk" or 1 not in iface.trunk_allowed_vlans:
            continue
        name = one_spelling(iface.name)
        if trunk_untagged_vlan(iface.trunk_allowed_vlans, iface.trunk_native_vlan) != 1:
            found.setdefault(name, iface.name)
    return [found[name] for name in sorted(found, key=_natural_port_sort_key)]


def _natives_not_carried(tree: CanonicalIntent) -> dict[int, dict[str, bool]]:
    """The trunks that state a native VLAN their allowed list does
    not hold, by that VLAN: the names
    :data:`_NATIVE_NOT_CARRIED_REVIEW` is written for, each with
    whether it is a trunk group or a port of one.

    Every interface record that is such a trunk is one name, as it is
    for a VLAN's ``tagged`` line: a LAG under its own name, and a
    member port that states the same lines under its own.  Each name
    is in the form the device writes it, once, in the order of the
    records.

    A name is a trunk group's where it has a trunk's form
    (``Trk<n>``) or is a LAG of the tree, and a port is in one where
    a LAG of the tree names it as a member: those are the ports the
    ``trunk`` lines of the output are written for.  It is asked of
    the tree, which those lines are written from, and not of the
    output read back.

    A port that some VLAN lists ``untagged`` is not among them: the
    output states an untagged VLAN for it, and the line would say
    otherwise.  (No parser makes such a tree: a trunk whose native
    VLAN is outside its list is listed ``untagged`` nowhere.)
    """
    untagged = {
        one_spelling(port)
        for vlan in tree.vlans for port in vlan.untagged_ports
    }
    in_a_group = {one_spelling(lag.name) for lag in tree.lags} | {
        one_spelling(port) for lag in tree.lags for port in lag.members
    }
    found: dict[int, dict[str, bool]] = {}
    for iface in tree.interfaces:
        native = iface.trunk_native_vlan
        if iface.switchport_mode != "trunk" or native is None:
            continue
        if trunk_untagged_vlan(iface.trunk_allowed_vlans, native) is not None:
            continue
        name = one_spelling(iface.name)
        if name in untagged:
            continue
        found.setdefault(native, {})[_as_the_device_writes(iface.name)] = (
            trunk_number(iface.name) is not None or name in in_a_group
        )
    return found


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def _svi_indexes(
    tree: CanonicalIntent, not_a_vlan: frozenset[str] = frozenset(),
) -> tuple[dict[str, Any], dict[int, Any]]:
    """The interfaces a VLAN stanza can take its addresses from: those
    whose name begins ``vlan``, by name; and by VLAN id, those whose
    name encodes one (:func:`.vlan_interfaces.vlan_id_of_name`) and
    that hold an IPv4 address and no VRF.  A name in *not_a_vlan* (an
    interface :func:`.vlan_interfaces.prepare` refused) is in neither."""
    vlan_ifaces_by_name = {
        iface.name: iface for iface in tree.interfaces
        if iface.name.lower().startswith("vlan")
        and iface.name.lower() not in not_a_vlan
    }
    # Pre-index VLAN-id-encoding interfaces so the SVI-IP lookup
    # below is O(1) per VLAN.  Covers Cisco-style ``Vlan10``, OPNsense
    # ``vlan0.10`` (the ``<if>`` element value the parser carries
    # through verbatim from the ``<optN>`` zone), and any other
    # interface whose name encodes a VLAN id (a sub-interface is
    # named ``Vlan<tag>`` by :func:`.vlan_interfaces.prepare`, by its
    # tag, before this is asked).  Used to recover
    # SVI L3 from cross-vendor sources that keep VLAN-id and
    # SVI-L3 on separate canonical objects (Finding 4 in
    # ``user_smoke_findings.md`` — OPNsense supergate fixture).
    iface_by_vlan_id: dict[int, Any] = {}
    for iface in tree.interfaces:
        vid = vlan_id_of_name(iface.name, not_a_vlan)
        if vid is not None and iface.ipv4_addresses:
            # VRF-bound IRB / SVI interfaces are NOT absorbable.
            # AOS-S's ``vlan N { ip address ... }`` stanza has no VRF
            # concept — collapsing a VRF-bound IRB into the vlan
            # block would silently strip the routing-instance
            # binding.  The Junos parser preserves these IRBs as
            # standalone interfaces (see ``juniper_junos/parse.py``
            # step 3 — IRBs with VRF bindings are NOT folded onto
            # their CanonicalVlan); the Aruba renderer must respect
            # that decision.  Surfaced by the Phase 4 mesh's
            # batfish_evpntype5_router1 fixture, where TENANT-A and
            # TENANT-B VRFs each carry irb.<vid> instances whose
            # IPs were ghosting onto sibling VLAN blocks.
            if iface.vrf:
                continue
            # First match wins — multiple SVIs for the same VLAN id
            # is a malformed canonical and shouldn't happen in
            # practice; we'd rather emit one SVI line than zero.
            iface_by_vlan_id.setdefault(vid, iface)
    return vlan_ifaces_by_name, iface_by_vlan_id


def _stanza_ipv4(
    vlan: Any, by_name: dict[str, Any], by_id: dict[int, Any],
) -> tuple[list[Any], Any]:
    """The IPv4 addresses a VLAN's stanza writes, and the interface
    they are taken from (``None`` where they are the VLAN's own): the
    VLAN's, or else those of its ``Vlan<N>`` interface, or else those
    of the interface whose name encodes its id."""
    if vlan.ipv4_addresses:
        return list(vlan.ipv4_addresses), None
    for iface in (by_name.get(f"Vlan{vlan.id}"), by_id.get(vlan.id)):
        if iface is not None and iface.ipv4_addresses:
            return list(iface.ipv4_addresses), iface
    return [], None


def _dhcp(
    tree: CanonicalIntent, by_name: dict[str, Any], by_id: dict[int, Any],
    not_a_vlan: frozenset[str] = frozenset(),
) -> Rendered:
    """The output's DHCP server (:func:`.dhcp_pools.render_pools`), for
    the VLAN stanzas it writes and the addresses its interfaces hold.

    A VLAN's stanza stands for ``Vlan<id>``, for the interface its
    addresses are taken from, and for a pool's interface whose name
    encodes the VLAN's id (:func:`.vlan_interfaces.vlan_id_of_name`: a Junos ``irb.10``,
    whose address the Junos parser puts on VLAN 10 itself) -- the same
    names whose addresses the stanza writes.  Whether the stanza serves
    the pool is then a matter of its subnets.  A name in *not_a_vlan*
    stands for no VLAN."""
    if not tree.dhcp_servers:
        return Rendered()
    encoded: dict[int, set[str]] = {}
    for pool in ticked(tree.dhcp_servers):
        vid = vlan_id_of_name(pool.interface, not_a_vlan) if pool.interface else None
        if vid is not None:
            encoded.setdefault(vid, set()).add(pool.interface.lower())
    stanzas: list[Stanza] = []
    for index, vlan in enumerate(ticked(tree.vlans)):
        addrs, taken_from = _stanza_ipv4(vlan, by_name, by_id)
        subnets: list[ipaddress.IPv4Network] = []
        for addr in addrs:
            try:
                subnets.append(ipaddress.IPv4Network(f"{addr.ip}/{addr.prefix_length}", strict=False))
            except ValueError:
                continue
        names = {f"vlan{vlan.id}", *encoded.get(vlan.id, ())}
        if taken_from is not None:
            names.add(taken_from.name.lower())
        stanzas.append(Stanza(index, vlan.id, tuple(subnets), frozenset(names)))
    own = OwnAddresses([*tree.interfaces, *synthesize_svis_from_vlan_l3(tree)])
    return render_pools(tree.dhcp_servers, stanzas, own)


def _one_value(tree: CanonicalIntent) -> tuple[CanonicalIntent, list[str]]:
    """*tree* with each value one value of its place, and what was
    said (:func:`netcanon.migration._one_value.one_value_tree`): an
    address AOS-S reads as one word is left out where it is not one,
    and a ``"`` in a name or a text it quotes is written ``'``."""
    return one_value_tree(
        tree, "AOS-S",
        addresses=(
            "domain", "ntp_servers", "dns_servers", "syslog_servers",
            "static_routes[].gateway",
        ),
        no_escape=(
            "hostname", "vlans[].name", "interfaces[].description",
            "snmp.location", "snmp.contact",
        ),
    )


def management_warnings(tree: Any) -> list[str]:
    """A warning for each review line of the output's management
    plane, read from the function the renderer writes it with
    (:func:`.management_plane.management_lines`), on the tree it
    writes."""
    if not isinstance(tree, CanonicalIntent):
        return []
    written, _ = _one_value(prepare_vlan_interfaces(tree).tree)
    return management_lines(
        written.domain, written.dns_servers, written.ntp_servers, written.syslog_servers,
    ).warnings


def pool_warnings(tree: Any) -> list[str]:
    """A warning for each review line of the output's DHCP server, read
    from the same function the renderer writes it with (:func:`_dhcp`),
    on the tree it writes (:func:`.vlan_interfaces.prepare`)."""
    if not isinstance(tree, CanonicalIntent):
        return []
    prepared = prepare_vlan_interfaces(tree)
    by_name, by_id = _svi_indexes(prepared.tree, prepared.not_a_vlan)
    return _dhcp(prepared.tree, by_name, by_id, prepared.not_a_vlan).warnings


def loopback_warnings(tree: Any) -> list[str]:
    """A warning for each loopback refused because it is disabled
    (:func:`_a_disabled_loopback`) and each loopback address written as
    a host address it was not (:func:`_loopback_addresses`), read from
    the functions the renderer writes the lines with, on the tree it
    writes."""
    if not isinstance(tree, CanonicalIntent):
        return []
    found: list[str] = []
    for iface in prepare_vlan_interfaces(tree).tree.interfaces:
        if _LOOPBACK_NAME_RE.fullmatch(iface.name):
            refused = _a_disabled_loopback(iface)
            found.extend([refused] if refused else _loopback_addresses(iface)[1])
    return found


def vlan_interface_warnings(tree: Any) -> list[str]:
    """A warning for each sub-interface written as a VLAN and each
    interface refused (:func:`.vlan_interfaces.prepare`), read from the
    function the renderer writes them with."""
    if not isinstance(tree, CanonicalIntent):
        return []
    return list(prepare_vlan_interfaces(tree).warnings)


def _vrrp_group_left_out(group: Any) -> str | None:
    """Why no ``vrrp vrid`` stanza is written for *group*, or ``None``.

    AOS-S runs IETF VRRP alone, numbers a virtual router 1 through 255,
    and runs one only once it has an address ("The VR can be enabled
    only after configuring the first virtual IP address", HPE's AOS-S
    16.11 Multicast and Routing Guide).
    """
    if group.mode != "vrrp":
        return (
            f"vrrp_groups[{group.group_id}].mode={group.mode!r} "
            f"has no AOS-S equivalent"
        )
    if not 1 <= group.group_id <= 255:
        return (
            f"VRRP group {group.group_id} is not written: AOS-S takes a "
            f"vrid of 1 through 255"
        )
    if not group.virtual_ips:
        what = (
            "the renderer writes the IPv4 addresses of a vrid only, and "
            "the group has none" if group.virtual_ipv6s
            else "the source states no virtual address for it, and AOS-S "
            "runs a vrid only once it has one"
        )
        return f"VRRP group {group.group_id} is not written: {what}"
    return None


def render_intent(tree: Any) -> str:  # noqa: C901
    """Render a :class:`CanonicalIntent` to AOS-S ``show running-
    config`` text.

    Raises:
        RenderError: If *tree* is not a CanonicalIntent.
    """
    if not isinstance(tree, CanonicalIntent):
        raise RenderError(
            "aruba_aoss: tree must be a CanonicalIntent.",
            yang_path="/",
        )

    # An interface that stands for a VLAN is that VLAN, by the tree's
    # own id: a routed sub-interface is VLAN <tag>, tagged on its port,
    # and a VLAN interface its record names is that record's
    # ``Vlan<id>``; what cannot be is a review line where its stanza
    # would be (:mod:`.vlan_interfaces`).
    prepared = prepare_vlan_interfaces(tree)
    tree = prepared.tree

    # An address AOS-S reads as one word is left out where it is not
    # one; a name or a text it writes between quotes, which HPE
    # documents no escape for (only ``banner motd`` takes escape
    # characters), has each ``"`` written ``'``.  Both are said.
    # Policy: :mod:`netcanon.migration._one_value`.
    tree, one_value_said = _one_value(tree)
    lines: list[str] = []
    lines.append(
        "; generated by netcanon translator (aruba_aoss codec)"
    )
    lines += [f"; {said}" for said in one_value_said]

    if tree.hostname:
        lines.append(f'hostname "{_esc(tree.hostname)}"')

    # The domain, each resolver at a priority of its own, the time
    # servers in SNTP form with the mode and ``timesync`` that make the
    # switch poll them, and the syslog servers; what AOS-S is not
    # given is a review line (:mod:`.management_plane`).
    lines += management_lines(
        tree.domain, tree.dns_servers, tree.ntp_servers, tree.syslog_servers,
    ).lines
    # The zone: UTC and an offset all year, in minutes; any other name
    # is a review line (netcanon/migration/_time_zones.py).
    if tree.timezone:
        lines += time_timezone_lines(tree.timezone)

    # SNMP (Tier 2)
    if tree.snmp is not None and (
        tree.snmp.communities or tree.snmp.location
        or tree.snmp.contact or tree.snmp.trap_hosts
        or tree.snmp.v3_users
    ):
        # AOS-S quotes a credential and documents no escape (only
        # `banner motd` takes escape characters), so a `"` in it ends the
        # value and the rest is CLI words.  A community that cannot stand
        # in its quotes is left out, with every trap host that would
        # carry it.  Policy: :mod:`netcanon.migration._one_value`.
        # Every community is given the ``Operator`` view, which leaves
        # out the CONFIG MIB: of the two views it opens fewer objects,
        # and the tree states none.  A read-write one is
        # ``unrestricted`` (read and set).
        for c in tree.snmp.communities:
            if breaks_its_quotes(c.community):
                lines.append("; " + left_out("an SNMP community", "AOS-S"))
                continue
            access = " unrestricted" if c.read_write else ""
            lines.append(
                f'snmp-server community "{c.community}" Operator{access}'
            )
        if tree.snmp.location:
            lines.append(f'snmp-server location "{tree.snmp.location}"')
        if tree.snmp.contact:
            lines.append(f'snmp-server contact "{tree.snmp.contact}"')
        for host in tree.snmp.trap_hosts:
            # A host sent SNMPv3 notifications is not a v2c host: it is
            # written after the users (`v3_trap_lines`).
            if host.v3_user:
                continue
            # A host sent informs ends its line `inform` (HPE,
            # `snmp-server host ... [inform [retries <n>] [timeout
            # <n>]]`), the switch's own retries and timeout; a
            # comment line that stands for one names it.
            inform = " inform" if host.notification == "inform" else ""
            community = tree.snmp.community_of(host)
            if breaks_its_quotes(community):
                lines.append("; " + left_out(
                    f"snmp-server host {host.address}{inform}", "AOS-S",
                ))
                continue
            # A host line names the community its traps are sent
            # with, the host's own; where the tree holds none, none
            # is invented (`no_trap_community`).
            if not community:
                lines.append(no_trap_community(
                    ";", f"snmp-server host {host.address}{inform}",
                ))
                continue
            lines.append(
                f'snmp-server host {host.address} community '
                f'"{community}"{inform}'
            )
        # SNMPv3 users — emit the user line + (if group bound)
        # the group-binding line, each protocol from
        # :data:`_SNMPV3_AUTH` and :data:`_SNMPV3_PRIV`; a user of a
        # protocol the AOS-S syntax names no keyword for is a review
        # line in place of the user and of its group binding.  The
        # switch answers SNMPv3 only after ``snmpv3 enable``, written
        # once, ahead of the first user written.
        snmpv3_enabled = False
        users_written: dict[str, CanonicalSNMPv3User] = {}
        for u in tree.snmp.v3_users:
            # ⚠️ This slot takes the operator's PASSPHRASE -- AOS-S derives
            # the localised USM key from it when the user is created.  A value
            # that is ALREADY a key (NX-OS `localizedkey`, Junos
            # `authentication-key`, VyOS `encrypted-password`, AOS-CX
            # ciphertext, FortiGate `ENC`) run through that derivation a second
            # time yields a user that commits cleanly and authenticates nobody.
            # Refuse it; a passphrase source was already correct and is
            # untouched.  The group binding goes with the refused user -- a
            # `snmpv3 group ... user ...` line naming a user that was never
            # created is a dangling reference.
            # Policy: :mod:`netcanon.migration._usm_keys`.
            if refuses_snmpv3_user(u, tree.source_vendor):
                kind = user_usm_kind(u, tree.source_vendor)
                lines.append(
                    f'; snmpv3 user "{u.name}" -- review: a {kind} USM key '
                    f'belongs to the source agent, so AOS-S cannot re-derive '
                    f'it; re-create this user and re-key it on the target'
                )
                continue
            if any(
                breaks_its_quotes(v) for v in (
                    u.name, u.group, u.auth_passphrase, u.priv_passphrase,
                )
            ):
                lines.append(
                    "; " + left_out(f"snmpv3 user {u.name}", "AOS-S")
                )
                continue
            # A privacy key that names no cipher is said in place of
            # the user: written with another cipher, or with none, it
            # is not the user the source holds.
            said = unstated_cipher(u, tree.source_vendor, "aruba_aoss")
            if said:
                lines.append("; " + said)
                continue
            lacked = protocols_lacked(u, _SNMPV3_AUTH, _SNMPV3_PRIV)
            if lacked:
                lines.append("; " + review_line(
                    f"snmpv3 user {u.name}",
                    f"the AOS-S snmpv3 user syntax names no "
                    f"{' and no '.join(lacked)}, and a user written with "
                    f"another would not match its manager; re-create this "
                    f"user on the target",
                ))
                continue
            parts = [f'snmpv3 user "{u.name}"']
            if u.auth_protocol:
                auth = _SNMPV3_AUTH[u.auth_protocol.lower()]
                parts.append(f'auth {auth} "{u.auth_passphrase}"')
            if u.priv_protocol:
                priv = _SNMPV3_PRIV[u.priv_protocol.lower()]
                parts.append(f'priv {priv} "{u.priv_passphrase}"')
            if not snmpv3_enabled:
                lines.append("snmpv3 enable")
                snmpv3_enabled = True
            lines.append(" ".join(parts))
            users_written[u.name] = u
            # A group of the switch's own, from AOS-S, is bound; a user
            # from another platform is put in the group that gives what
            # its source group grants, as near as the switch has one
            # (:func:`snmpv3_group_granting`), and where that is not the
            # grant, or there is none, it is said
            # (:func:`snmpv3_group_said`).
            if binds_snmpv3_group(u, tree.source_vendor):
                lines.append(
                    f'snmpv3 group "{u.group}" user "{u.name}" '
                    f'sec-model ver3'
                )
            else:
                granting = snmpv3_group_granting(u, tree.source_vendor)
                if granting:
                    lines.append(
                        f'snmpv3 group "{granting}" user "{u.name}" '
                        f'sec-model ver3'
                    )
            said = snmpv3_group_said(u, tree.source_vendor)
            if said:
                lines.append("; " + said)
        # The hosts sent SNMPv3 notifications, after the users they name
        # (:mod:`.snmp_v3_traps`).
        lines.extend(v3_trap_lines(
            (host for host in tree.snmp.trap_hosts if host.v3_user),
            users_written,
        ))

    # RADIUS servers (Tier 2).  Emit one ``radius-server host``
    # line per server, with the inline key form (keeps each
    # server's secret co-located with its host for readability —
    # AOS-S accepts both inline and global-key forms).  When the
    # canonical record carries non-default UDP ports, emit a
    # companion ``radius-server host <ip> auth-port <N> acct-port
    # <N>`` line — AOS-S 16.10 Access Security Guide documents the
    # cumulative-update grammar (each repeated ``radius-server
    # host <ip>`` line refines the same entry).  Default ports
    # (1812 / 1813) are silenced to keep the wire minimal so
    # existing real-capture round-trips don't pick up spurious
    # ``auth-port 1812`` lines.
    for server in tree.radius_servers:
        # (#482) See netcanon/migration/_radius_secrets.py — AOS-S reads
        # this slot as the literal shared secret, so a foreign encrypted
        # blob must be refused rather than quoted into it.
        if server.key and radius_secret_is_migratable(
            server.key, tree.source_vendor, "aruba_aoss",
        ):
            if server.key.startswith(AOSS_ENVELOPE):
                # The switch's own ``encrypted-key``, going back to AOS-S.
                lines.append(
                    f'radius-server host {server.host} '
                    f'encrypted-key "{server.key[len(AOSS_ENVELOPE):]}"'
                )
            elif breaks_its_quotes(unwrap_native_secret(server.key)):
                # AOS-S quotes the key with no escape: the one-value
                # rule's, left out with the server kept.
                lines.append(f"radius-server host {server.host}")
                lines.append("; " + left_out(
                    f"the key of RADIUS server {server.host}", "AOS-S",
                ))
            else:
                lines.append(
                    f'radius-server host {server.host} '
                    f'key "{unwrap_native_secret(server.key)}"'
                )
        else:
            lines.append(f"radius-server host {server.host}")
            if server.key:
                lines.append(
                    format_radius_review_comment(
                        server.host,
                        comment_syntax="semicolon",
                        target_label="Aruba AOS-S",
                        secret=server.key,
                    )
                )
        if server.auth_port != 1812 or server.acct_port != 1813:
            lines.append(
                f"radius-server host {server.host} "
                f"auth-port {server.auth_port} "
                f"acct-port {server.acct_port}"
            )

    # Local users (Tier 2).  AOS-S holds one manager and one operator
    # account (`accounts`): the first user of each role it can take is
    # written, and every other user is a ``review:`` comment that says
    # why -- a second account of a role, an operator with no manager
    # beside it (alone, it is a manager account), no password, or a
    # secret AOS-S cannot take (the shared
    # :mod:`netcanon.migration._user_secrets` policy).
    lines.extend(account_lines(tree.local_users))

    # LAGs — AOS-S uses a single top-level ``trunk <ports> <name>
    # <type>`` line per trunk.  Vendor-native LAG names (e.g.
    # Cisco ``Port-channel1``) are translated to AOS-S trunk names
    # (``trk1``), one a LAG (:func:`_trunk_names`), so the output is
    # syntactically valid.
    #
    # ``given_back``: the ports that these lines, and the VLAN lists
    # below, give back to the parser (:func:`_given_back`).  Asked of
    # each line as it is written, and used where the ``interface``
    # stanzas are.
    given_back: set[str] = set()
    trunks = _trunk_names(tree)
    trunks_at = len(lines)
    for lag in tree.lags:
        if not lag.members:
            # Empty LAG — AOS-S has no syntax for declaring one
            # without members.  Emit a comment so the information
            # doesn't silently vanish.
            lines.append(
                f"; LAG {lag.name} declared without members — "
                f"cannot emit without ports"
            )
            continue
        port_list = _format_port_list(lag.members)
        trunk_name = trunks[lag.name]
        if trunk_name is None:
            lines.append("; review: " + review(
                f"the LAG {lag.name} is not written, and its ports ({port_list}) are in "
                f"no trunk: AOS-S has {_MOST_TRUNKS} trunks at most, and every number "
                f"is in use"
            ))
            continue
        trunk_type = _lag_mode_to_aos_type(lag.mode)
        lines.append(f"trunk {port_list} {trunk_name} {trunk_type}")
        given_back.update(_given_back(_members_read_from(lines[-1]), lag.members))
        if lag.mode == ACTIVE_BACKUP:
            lines.append(f"; {active_backup_review(trunk_name)}")

    # VLANs — the architecturally interesting part.  AOS-S's
    # VLAN-centric port membership is our canonical model's
    # natural form, so this is a direct projection.
    vlan_ifaces_by_name, iface_by_vlan_id = _svi_indexes(tree, prepared.not_a_vlan)
    # The switch's DHCP server, decided before the VLAN stanzas: a
    # VLAN that serves a pool states ``dhcp-server`` in its stanza.
    static_v6 = static_ipv6_by_name(tree.interfaces)
    client_v6 = ipv6_client_by_name(tree.interfaces)
    dhcp = _dhcp(tree, vlan_ifaces_by_name, iface_by_vlan_id, prepared.not_a_vlan)
    # Track which interfaces were absorbed so the per-iface emission
    # loop skips them (otherwise we'd emit `interface vlan0.10` after
    # the L3 was already rolled into `vlan 10`).
    absorbed_iface_names: set[str] = set()
    # And which a stanza stands for, whether or not it took anything of
    # them: a name that begins ``vlan`` and is none of these is written
    # as any other name of no AOS-S form is, with what it holds.
    stood_for: set[str] = set()
    # AOS-S runs a ``vrrp vrid`` instance only on a switch that enables
    # VRRP for IPv4 (``router vrrp ipv4 enable`` in HPE's AOS-S 16.08
    # Multicast and Routing Guide, before any VLAN's ``vrrp vrid``);
    # a 16.11 printout holds it as the context written here, and
    # ``router vrrp`` alone does not run VRRP, which the parser reads
    # (``parse._RouterVrrp``).  Emit it once when any interface
    # carries a classic-VRRP group.  Up to 0.8.2 the line was
    # ``router vrrp`` alone, and no group written here ran.
    if any(
        _vrrp_group_left_out(g) is None
        for iface in tree.interfaces
        for g in iface.vrrp_groups
    ):
        lines.extend(("router vrrp", "   ipv4 enable", "   exit"))
    # The trunks whose native VLAN their list leaves out, by VLAN.
    # Each is taken from here by the first stanza of its VLAN; what is
    # left when the stanzas are written has no stanza to stand in.
    not_carried = _natives_not_carried(tree)
    # VLAN 1.  A name the output tags somewhere and lists untagged
    # nowhere stays in the DEFAULT_VLAN unless a line takes it out, so
    # VLAN 1's stanza says ``no untagged`` for it: after the ``name``
    # line and before the lists, the order of HPE's examples from 15.14 on
    # (the parser reads a ``no`` line above the lists as removing
    # nothing, which on lists that share no name is the tree they were
    # written from).  A tree with no VLAN 1 record gets the stanza,
    # first, where it has such a name or a trunk that carries VLAN 1
    # tagged; it has no ``name`` line (the tree holds none, and the
    # switch keeps its own).
    has_vlan_1 = any(vlan.id == 1 for vlan in tree.vlans)
    tagged_in_1 = [] if has_vlan_1 else _tagged_in_vlan_1(tree)
    on_vlan_1 = {one_spelling(port) for port in tagged_in_1} | {
        one_spelling(port)
        for vlan in tree.vlans if vlan.id == 1
        for port in (*vlan.untagged_ports, *vlan.tagged_ports)
    }
    out_of_1 = _out_of_vlan_1(tree, on_vlan_1)
    of_no_vlan = _trunks_of_no_vlan(tree, on_vlan_1)
    routed_in_none = _routed_in_no_vlan(tree, on_vlan_1)
    taken_out = {one_spelling(port) for port in out_of_1}

    def _said_of(vid: int) -> list[str]:
        """The review lines of the names :data:`not_carried` holds for
        *vid*, taken from it."""
        return [
            "   " + _native_not_carried_line(
                port, vid, grouped, one_spelling(port) in taken_out,
            )
            for port, grouped in not_carried.pop(vid, {}).items()
        ]

    if not has_vlan_1 and (out_of_1 or tagged_in_1):
        opens_at = len(lines)
        lines.append("vlan 1")
        if out_of_1:
            lines.append(f"   no untagged {_format_port_list(out_of_1)}")
        if tagged_in_1:
            lines.append(f"   tagged {_format_port_list(tagged_in_1)}")
            _untagged, tagged = _lists_read_from("\n".join(lines[opens_at:]))
            given_back.update(_given_back(tagged, tagged_in_1))
        lines.extend(_said_of(1))
        lines.append("   exit")
    for index, vlan in enumerate(tree.vlans):
        opens_at = len(lines)
        lines.append(f"vlan {vlan.id}")
        if vlan.name:
            lines.append(f'   name "{_esc(vlan.name)}"')
        if vlan.id == 1 and out_of_1:
            lines.append(f"   no untagged {_format_port_list(out_of_1)}")
            out_of_1 = []           # (a second record of VLAN 1 says it no more)
        if vlan.untagged_ports:
            lines.append(
                f"   untagged {_format_port_list(vlan.untagged_ports)}"
            )
        if vlan.tagged_ports:
            lines.append(
                f"   tagged {_format_port_list(vlan.tagged_ports)}"
            )
        if vlan.untagged_ports or vlan.tagged_ports:
            untagged, tagged = _lists_read_from("\n".join(lines[opens_at:]))
            given_back.update(_given_back(untagged, vlan.untagged_ports))
            given_back.update(_given_back(tagged, vlan.tagged_ports))
        # After the lists, and after they were read back: a comment
        # is no line of theirs.
        lines.extend(_said_of(vlan.id))
        # SVI absorption — codepath 2 of 3.  See
        # ._svi_absorption for the full rule.  SVI address may live
        # on:
        #   1. the canonical VLAN itself (same-vendor round-trip);
        #   2. a ``Vlan<N>`` CanonicalInterface (Cisco-style cross-
        #      vendor input);
        #   3. ANY CanonicalInterface whose name encodes the VLAN id
        #      (:func:`.vlan_interfaces.vlan_id_of_name`: OPNsense
        #      ``vlan0.10``, Junos ``irb.10``, generic ``vlan10``).  A
        #      sub-interface and a VLAN interface its record names are
        #      ``Vlan<id>`` by now (:mod:`.vlan_interfaces`).
        # Honour whichever has data so all three input shapes render
        # identically (:func:`_stanza_ipv4`).  The corresponding
        # sibling iface is skipped further down the interface emission
        # loop.
        svi_iface = vlan_ifaces_by_name.get(f"Vlan{vlan.id}")
        id_match = iface_by_vlan_id.get(vlan.id)
        stood_for.update(i.name for i in (svi_iface, id_match) if i is not None)
        addrs, taken_from = _stanza_ipv4(vlan, vlan_ifaces_by_name, iface_by_vlan_id)
        if taken_from is not None:
            absorbed_iface_names.add(taken_from.name)
        for addr in addrs:
            lines.append(
                f"   ip address {addr.ip}/{addr.prefix_length}"
            )
        lines.extend(
            f"   ; review: {said}" for said in anycast_said(addrs, f"vlan {vlan.id}")
        )
        # ``ip address dhcp-bootp``: the VLAN's interface takes its
        # address from a DHCP server, the form a switch's factory
        # configuration has in VLAN 1, which the parser reads back.
        # Up to 0.8.2 it was not written, and the VLAN came out with
        # no address.  A VLAN takes one or the other: beside a static
        # address it is said instead, also for the interface the
        # address was taken from (``irb.10``).
        if any(i is not None and i.dhcp_client for i in (svi_iface, taken_from)):
            if addrs:
                lines.append("   ; review: " + review(
                    _DHCP_BESIDE_AN_ADDRESS, f"vlan {vlan.id}",
                ))
            else:
                lines.append("   ip address dhcp-bootp")
        # (#10) SVI IPv6 — CanonicalVlan is IPv4-only, so a vlan-context
        # ``ipv6 address`` rides on the sibling ``Vlan<N>`` (or vlan-id-
        # encoding) interface.  Emit it inside the vlan stanza so the
        # absorbed SVI carries v6 on aoss round-trip AND cross-vendor
        # input (was a silent, undeclared drop).  Mirror the IPv4 lookup:
        # Vlan<N> first, then any vlan-id-encoding interface.  Where the
        # source has the interface's stanza more than once each made a
        # record, and the addresses and the client are those of them all.
        v6_source = svi_iface if svi_iface is not None else id_match
        if v6_source is not None:
            v6_source = v6_source.model_copy(update={
                "ipv6_addresses": static_v6.get(v6_source.name.lower(), []),
                "dhcp_client_v6": client_v6.get(v6_source.name.lower(), ""),
            })
        if v6_source is not None and v6_source.ipv6_addresses:
            absorbed_iface_names.add(v6_source.name)
            lines.extend(
                f"   ; review: {said}"
                for said in link_local_length_reviews("AOS-S", v6_source)
            )
            for addr in v6_source.ipv6_addresses:
                lines.append("   " + _ipv6_address_line(addr))
            lines.extend(
                f"   ; review: {said}"
                for said in anycast_said(v6_source.ipv6_addresses, f"vlan {vlan.id}")
            )
        if v6_source is not None:
            lines.extend(_ipv6_client_lines(v6_source, f"vlan {vlan.id}"))
        # The switch's DHCP server serves on this VLAN: after its
        # addresses, as the switch prints it (:mod:`.dhcp_pools`).
        if index in dhcp.serving:
            lines.append("   dhcp-server")
        # VRRP groups — emit nested ``vrrp vrid N`` sub-blocks
        # (Wave B v0.2.0).  AOS-S only mounts VRRP inside ``vlan N``
        # blocks; the canonical model attaches groups to a sibling
        # ``Vlan<N>`` :class:`CanonicalInterface`.  Source the
        # group list from whichever sibling interface the address
        # lookup resolved (Vlan<N> first, then any vlan-id-encoding
        # iface), so cross-vendor input shapes route through here
        # identically to native AOS-S round-trip.
        vrrp_source = svi_iface if svi_iface is not None else id_match
        if vrrp_source is not None and vrrp_source.vrrp_groups:
            # Mark the sibling interface as absorbed so the per-iface
            # emission loop below doesn't emit a duplicate
            # ``interface Vlan<N>`` stanza.  This handles the case
            # where the SVI iface carries VRRP but no IP (rare on
            # AOS-S — the L3 normally lives on the VLAN block, not
            # the synthesised Vlan<N> interface).
            absorbed_iface_names.add(vrrp_source.name)
        if vrrp_source is not None:
            own = {
                a.ip for a in (*vlan.ipv4_addresses, *vrrp_source.ipv4_addresses)
            }
            for group in vrrp_source.vrrp_groups:
                left = _vrrp_group_left_out(group)
                if left is not None:
                    lines.append("   ; review: " + review(left, f"vlan {vlan.id}"))
                    continue
                lines.append(
                    f"   vrrp vrid {group.group_id}"
                )
                # The owner of a group is the router one of whose own
                # addresses the group backs up: its priority is 255 and
                # is not stated.  AOS-S has it said, ``owner``, where
                # another platform works it out from the address; any
                # other router of the group is a ``backup``, the role
                # the guide has set first.  What an AOS-S config itself
                # calls ``owner`` stays that.
                priority = group.priority
                owner = any(vip in own for vip in group.virtual_ips) or (
                    priority == 255 and tree.source_vendor == "aruba_aoss"
                )
                lines.append("      owner" if owner else "      backup")
                if priority == 255 and not owner:
                    priority = 254
                    lines.append("      ; review: " + review(
                        "the source gives this router the priority of the "
                        "group's owner, 255, and AOS-S gives that only to a "
                        "router that has the group's address: 254 is written",
                        f"vlan {vlan.id}, vrrp vrid {group.group_id}",
                    ))
                # A line an address: "Additional IP addresses can be
                # configured without disabling the VR".
                for vip in group.virtual_ips:
                    lines.append(f"      virtual-ip-address {vip}")
                if group.virtual_ipv6s:
                    lines.append("      ; review: " + review(
                        f"the IPv6 virtual addresses of VRRP group "
                        f"{group.group_id} are not written: the renderer "
                        f"writes the IPv4 addresses of a vrid only",
                        f"vlan {vlan.id}, vrrp vrid {group.group_id}",
                    ))
                if not owner and priority != 100:
                    lines.append(f"      priority {priority}")
                if not 1 <= group.advertisement_interval <= 40:
                    lines.append("      ; review: " + review(
                        "AOS-S takes an advertise-interval of 1 through 40 "
                        "seconds, so the group keeps the default of 1; the "
                        "routers of a group have to state the same one",
                        f"vlan {vlan.id}, vrrp vrid {group.group_id}",
                    ))
                elif group.advertisement_interval != 1:
                    lines.append(
                        f"      advertise-interval {group.advertisement_interval}"
                    )
                # Preemption is on unless it is turned off.
                if not group.preempt:
                    lines.append("      no preempt-mode")
                if group.authentication:
                    # The key is a secret: the line says where, never
                    # what.
                    lines.append("      ; review: " + review(
                        "AOS-S has no VRRP authentication and takes no "
                        "packet that carries one: the group is written "
                        "without the source's key, and its other routers "
                        "have to run without one too",
                        f"vlan {vlan.id}, vrrp vrid {group.group_id}",
                    ))
                # ``enable`` is the platform-mandatory activation
                # token — emit it for every group so AOS-S actually
                # starts the election.
                lines.append("      enable")
                lines.append("      exit")
        lines.append("   exit")
    # A native VLAN that has no record has no stanza.  The parsers
    # make a record for every native id a config states, so this is a
    # tree no parser made; the line is written all the same, where
    # the stanza would stand.
    for native, ports in not_carried.items():
        for port, grouped in ports.items():
            lines.append(_native_not_carried_line(
                port, native, grouped, one_spelling(port) in taken_out,
            ))

    # OOBM (out-of-band management) — AOS-S has a top-level `oobm`
    # block that's NOT a regular interface stanza.  When the cross-
    # vendor port-rename mesh maps an mgmt-kind interface (e.g.
    # Cisco GigabitEthernet0/0, Arista Management1) to "oobm",
    # render emits the dedicated block here and the per-iface loop
    # below skips it.  See Aruba Management & Configuration Guide
    # for AOS-S 16.10, "Out-of-Band Management" chapter.
    oobm_iface = next(
        (i for i in tree.interfaces if i.name == "oobm"), None,
    )
    if oobm_iface is not None:
        lines.append("oobm")
        for addr in oobm_iface.ipv4_addresses:
            lines.append(
                f"   ip address {addr.ip}/{addr.prefix_length}"
            )
        # The management port's DHCP client, as a 2930M prints it
        # in ``oobm``.
        if oobm_iface.dhcp_client:
            if oobm_iface.ipv4_addresses:
                lines.append("   ; review: " + review(
                    _DHCP_BESIDE_AN_ADDRESS, "oobm",
                ))
            else:
                lines.append("   ip address dhcp-bootp")
        # IPv6 on OOBM: the `oobm ipv6 default-gateway` form is
        # documented at the top level.  An `ipv6 address` inside
        # the oobm context is unverified against AOS-S docs as of
        # this writing; we emit a comment flagging it for operator
        # review rather than guessing the syntax.
        for v6 in oobm_iface.ipv6_addresses:
            lines.append("   ; " + review_line(
                f"ipv6 address {v6.ip}/{v6.prefix_length}",
                "AOS-S oobm IPv6 syntax not auto-emitted",
            ))
        # The DHCPv6 client is a line a 2930M prints here; ``autoconfig``
        # is not, and has a row (``ArubaAOSSCodec.clients_left_out``).
        # A static global address is the comment line above, no address.
        if oobm_iface.dhcp_client_v6 == "dhcp6":
            if has_a_global_ipv6(oobm_iface.ipv6_addresses):
                lines.append("   ; review: " + review(_OOBM_CLIENT_AND_AN_ADDRESS, "oobm"))
            else:
                lines.extend(_ipv6_client_lines(oobm_iface, "oobm"))
        if any(i.name == "oobm" and not i.enabled for i in tree.interfaces):
            lines.append("   ; review: " + review(_OOBM_SHUT_ON_THE_SOURCE, "oobm"))
        lines.append("   exit")

    # Physical / named interfaces.  Skip Vlan<N> stubs that were
    # already handled inside the VLAN stanza, and skip oobm (handled
    # above as a top-level block).
    #
    # Collision detection: cross-vendor port-rename can map two
    # distinct source interfaces to the same Aruba name (Cisco c9300's
    # ``AppGigabitEthernet1/0/1`` and ``TenGigabitEthernet1/0/1`` both
    # collapse to AOS-S ``1/1`` because they share the same stack/
    # module/port coordinates and Aruba has no dedicated app-hosting
    # virtual concept).  Emitting two ``interface 1/1`` stanzas would
    # be rejected by AOS-S.  Group physical interfaces by name; emit
    # only the FIRST occurrence and surface every collision via a
    # comment-form review block so the operator can decide which
    # source to keep / which to drop manually.  ``description`` is
    # the realistic disambiguator — cross-vendor port-rename rewrites
    # ``iface.name`` but preserves ``description`` from the source
    # config, so operators see the original vendor-name in the
    # collision review block.
    physical_ifaces: list[Any] = []
    reviewed: set[str] = set()
    for iface in tree.interfaces:
        lname = iface.name.lower()
        # An interface that stands for a VLAN and cannot be written as
        # one, or a unit of a port with no tag, which AOS-S has no form
        # for: its review line, once, where its stanza would be (none for
        # a unit that holds nothing).
        if lname in prepared.not_a_vlan:
            if lname not in reviewed and iface.name in prepared.review:
                reviewed.add(lname)
                lines.append(prepared.review[iface.name])
            continue
        # One a VLAN's stanza stands for, or that is written as a
        # VLAN, has no stanza of its own.  Any other name that begins
        # ``vlan`` (a FortiOS loopback called ``vlan-guest``) is
        # written as other names of no AOS-S form are, with what it
        # holds: skipped here, it vanished from the output.
        if lname.startswith("vlan") and (
            iface.name in stood_for or lname in prepared.as_vlans
        ):
            continue
        if iface.name == "oobm":
            continue
        # Drop interfaces whose L3 was already absorbed into a VLAN
        # block above (covers OPNsense-style ``vlan0.10`` SVI
        # entries — see SVI-IP lookup in the VLAN render loop).
        if iface.name in absorbed_iface_names:
            continue
        # Foreign-vendor source-port stub elision (Finding 8 in
        # ``user_smoke_findings.md``).  When the canonical name
        # doesn't match an AOS-S native shape AND the iface has no
        # body content beyond default ``enabled=True``, drop it.
        # Mirrors the Junos tiered-elision policy from
        # ``juniper_junos/render.py``.  Foreign names with real body
        # (description, IPs, MTU, disabled) are KEPT so operators
        # see the source content even though the port name will
        # need post-deploy editing.  Native-shape names with empty
        # bodies are KEPT for round-trip stability (matches Junos
        # treatment of ``ge-0/0/0``-shape stubs).
        if not _IS_AOS_PHYSICAL_PORT_RE.match(iface.name) and not _has_renderable_body(iface):
            continue
        physical_ifaces.append(iface)
    # Grouped by the name as it is WRITTEN: ``trk1`` and ``Trk1`` are
    # one header, ``interface Trk1``.
    seen_names: dict[str, list[Any]] = {}
    name_order: list[str] = []
    for iface in physical_ifaces:
        header = _stanza_name(iface.name)
        if header not in seen_names:
            seen_names[header] = []
            name_order.append(header)
        seen_names[header].append(iface)
    # Surface collisions up-front so the comment block reads as a
    # contiguous review header rather than getting interleaved with
    # the per-interface stanzas below.
    for nm in name_order:
        group = seen_names[nm]
        if len(group) <= 1:
            continue
        lines.append(
            f"; interface {nm} collides — kept first occurrence, "
            f"skipped {len(group) - 1} duplicate(s) (review)"
        )
        for dup in group:
            descriptor = dup.description or dup.name
            lines.append(f";   collided source: {descriptor}")

    rendered_names: set[str] = set()
    for iface in physical_ifaces:
        lname = iface.name.lower()
        if _stanza_name(iface.name) in rendered_names:
            # Duplicate canonical name maps to the same Aruba port —
            # already flagged in the comment block above; skip the
            # stanza so AOS-S doesn't see two ``interface <name>``.
            continue
        rendered_names.add(_stanza_name(iface.name))
        # A stanza that would say ``enable`` and nothing else is not
        # written for a port that a ``trunk`` line or a VLAN's list of
        # this output gives back to the parser (``given_back``).  The
        # device prints a stanza only for a port with a setting of its
        # own, and the parser gives a port such a line names the
        # record an empty stanza makes, so the port reads back the
        # same either way.  A port no line gives back keeps its
        # stanza: nothing else would say it is there.  So does a name
        # that is not in one of the device's own forms, which is
        # written as it always was.
        if (
            iface.enabled
            and not iface.description
            and not iface.ipv4_addresses
            and not iface.ipv6_addresses
            and not iface.dhcp_client
            and client_v6.get(iface.name.lower()) not in IPV6_CLIENT_LINES
            and _is_a_port_of_the_device(iface.name)
            and one_spelling(iface.name) in given_back
            and one_spelling(iface.name) not in of_no_vlan | routed_in_none
            and not a_mode_not_written("aruba_aoss", iface.switchport_mode)
        ):
            continue
        # A loopback is ``interface loopback <N>``, with a space, and
        # its addresses are given with no mask (:func:`_stanza_name`,
        # :func:`_loopback_addresses`).  See Aruba Basic Operation
        # Guide for AOS-S 16.10, "Managing loopback interfaces".  One
        # the tree holds disabled is refused (:func:`_a_disabled_loopback`).
        refused = (
            _a_disabled_loopback(iface)
            if _LOOPBACK_NAME_RE.fullmatch(iface.name) else None
        )
        if refused:
            lines.append(f"; review: {refused}")
            continue
        lines.append(f"interface {_stanza_name(iface.name)}")
        if iface.description:
            lines.append(f'   name "{_esc(iface.description)}"')
        # Skip enable/disable + routing markers on logical
        # interfaces (loopback is always-up, has no routing toggle).
        is_logical = lname.startswith("loopback")
        if not is_logical:
            if iface.enabled:
                lines.append("   enable")
            else:
                lines.append("   disable")
        # A port in a mode AOS-S is not written in: it is in none of
        # the output's VLANs (:func:`.._helpers.mode_not_written_review`).
        if a_mode_not_written("aruba_aoss", iface.switchport_mode):
            lines.append("   ; review: " + mode_not_written_review(
                "AOS-S", iface, _stanza_name(iface.name),
            ))
        if one_spelling(iface.name) in of_no_vlan:
            lines.append("   ; review: " + review(
                _of_no_vlan(trunk_number(iface.name) is not None),
                f"interface {_stanza_name(iface.name)}",
            ))
        if one_spelling(iface.name) in routed_in_none:
            lines.append(_routed_in_no_vlan_line(iface))
        if _LOOPBACK_NAME_RE.fullmatch(iface.name):
            lines.extend(_loopback_addresses(iface)[0])
        elif iface.ipv4_addresses or iface.ipv6_addresses:
            # AOS-S configures an address in a VLAN's context, on a
            # loopback or on the OOBM port, and on no other
            # interface: a routed port or a routed LAG of another
            # vendor has no form.  Its lines are written as they
            # stand, so that the address stays in front of the
            # operator, and a review line ahead of them says where it
            # has to go, which holds the job (with none, the job said
            # ``completed``).  Which VLAN, and the port untagged in
            # it, is the operator's to choose.  A VLAN interface and
            # a routed sub-interface are written as their VLAN and
            # never reach here.
            where = f"interface {_stanza_name(iface.name)}"
            for written in _addresses_as_said(iface):
                lines.append("   ; review: " + review(
                    f"address {written}: AOS-S holds an address in a "
                    f"VLAN, on a loopback or on the OOBM port, not on "
                    f"this interface -- move it to the stanza of a VLAN "
                    f"this interface is untagged in",
                    where,
                ))
            if not is_logical:
                lines.append("   routing")
            for addr in iface.ipv4_addresses:
                lines.append(
                    f"   ip address {addr.ip}/{addr.prefix_length}"
                )
            # GAP-EVPN-3: IPv6 addresses.
            for v6 in iface.ipv6_addresses:
                lines.append("   " + _ipv6_address_line(v6))
            lines.extend(
                f"   ; review: {said}"
                for said in anycast_said(
                    [*iface.ipv4_addresses, *iface.ipv6_addresses], where,
                )
            )
        # A DHCP client on an interface that is not a VLAN's has no
        # place either: AOS-S takes an address from a DHCP server in a
        # VLAN (``ip address dhcp-bootp``) or in ``oobm``.
        if iface.dhcp_client and not _LOOPBACK_NAME_RE.fullmatch(iface.name):
            lines.append("   ; review: " + review(
                _DHCP_NOT_IN_A_VLAN, f"interface {_stanza_name(iface.name)}",
            ))
        if (
            client_v6.get(iface.name.lower()) in IPV6_CLIENT_LINES
            and not _LOOPBACK_NAME_RE.fullmatch(iface.name)
        ):
            lines.append("   ; review: " + review(
                _ipv6_client_not_in_a_vlan(client_v6[iface.name.lower()]),
                f"interface {_stanza_name(iface.name)}",
            ))
        # A group of an interface that is not a VLAN's has no place:
        # AOS-S configures VRRP in a VLAN context (the vlan stanza
        # above), so each is said here, and the job is held.
        for group in iface.vrrp_groups:
            lines.append("   ; review: " + review(
                f"{group.mode.upper()} group {group.group_id} is not "
                f"written: AOS-S configures VRRP in a VLAN context, and "
                f"this interface is not a VLAN",
                f"interface {_stanza_name(iface.name)}",
            ))
        lines.append("   exit")

    # Static routes: a line the device takes, or a review line that
    # says why there is none (:func:`_route_line`).
    for route in tree.static_routes:
        lines.append(_route_line(route, prepared.not_a_vlan))

    # The switch's DHCP server: its pools after every VLAN, and
    # ``dhcp-server enable`` after the last pool, since the switch
    # refuses to change a pool while the server is enabled.
    lines.extend(dhcp.lines)

    # A LAG whose trunk has another name than the LAG, ahead of the
    # ``trunk`` lines.
    lines[trunks_at:trunks_at] = [
        "; review: " + review(said)
        for said in _trunks_by_another_name(tree, trunks, physical_ifaces)
    ]

    return "\n".join(lines) + "\n"


def _ipv6_address_line(addr: Any) -> str:
    """The ``ipv6 address`` line of *addr*.  A link-local address has no
    prefix length on AOS-S, where it is always 64 (HPE's IPv6 guides).
    Up to 0.8.2 the length was written ahead of ``link-local``."""
    if addr.scope == "link-local":
        return f"ipv6 address {addr.ip} link-local"
    return f"ipv6 address {addr.ip}/{addr.prefix_length}"


def _addresses_as_said(iface: Any) -> list[str]:
    """Each address of *iface* as a review line names it: ``<ip>/<len>``,
    and an IPv6 link-local one with ``link-local`` after it."""
    said = [f"{addr.ip}/{addr.prefix_length}" for addr in iface.ipv4_addresses]
    for v6 in iface.ipv6_addresses:
        link_local = " link-local" if v6.scope == "link-local" else ""
        said.append(f"{v6.ip}/{v6.prefix_length}{link_local}")
    return said


def _is_address(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def _route_line(route: Any, not_a_vlan: frozenset[str] = frozenset()) -> str:
    """The line AOS-S takes for *route*, or a ``; review:`` line that
    says why it takes none.

    HPE: "The next-hop can be either a gateway IP address, a VLAN, or the
    keyword "reject" or "blackhole"" (ArubaOS-Switch Multicast and Routing
    Guide, YC.16.04, "Configuring a static route"), and the guide names
    no VRF.  So a next hop is written as one of those or not at all:

    * an address -- ``ip route <dest> <address>``, and a v4 default with
      no distance as ``ip default-gateway <address>`` (which has no
      distance form).  An interface the route also names is not written:
      AOS-S takes the address alone.
    * the discard (``Null0``) -- ``blackhole``, which discards with "no
      ICMP error notification" to the sender.  HPE's 16.11 guide has
      ``null-route`` in its place; whether 16.11 still takes
      ``blackhole`` is not established.  Whether the source
      answered such traffic with an ICMP unreachable is not in the tree.
    * a VLAN interface -- ``vlan <id>``: an interface whose name
      encodes the id (:func:`.vlan_interfaces.vlan_id_of_name`), which
      a sub-interface and a VLAN interface its record names are by the
      time a route is written.  A name in *not_a_vlan* (an interface
      :func:`.vlan_interfaces.prepare` refused) is no VLAN.
    * anything else -- a routed port, a LAG, a tunnel, a VRF, or no next
      hop at all -- has no form on AOS-S.  Written with the name where
      the hop goes, it was a line the switch refuses (``ip route
      10.2.0.0/16`` with nothing after it, ``ip route 10.0.0.0/8 Trk1``),
      and a route in a VRF was written into the switch's one table,
      where it routes traffic the source routed elsewhere.  It is left
      out, and the review line names it; the capability matrix holds
      the job (``/routing/static-route/interface`` and ``/vrf``).

    The administrative distance (canonical ``metric``; 0 = unset) is the
    ``distance N`` suffix.
    """
    dest = route.destination or ""
    gateway = route.gateway or ""
    hop = gateway if _is_address(gateway) else ""
    # A parser that reads an interface as the next hop (RouterOS, VyOS)
    # puts its name where the gateway goes.
    via = route.interface or ("" if hop else gateway)
    if route.vrf:
        return _route_review(route, f"is in VRF {route.vrf}, and AOS-S has no VRF")
    keyword = "ipv6" if ":" in dest else "ip"
    dist = f" distance {route.metric}" if route.metric else ""
    if hop:
        if keyword == "ip" and dest in ("0.0.0.0/0", "default") and not route.metric:
            return f"ip default-gateway {hop}"
        if dest == "default":
            dest = "0.0.0.0/0"
        return f"{keyword} route {dest} {hop}{dist}"
    if is_discard_hop(via):
        return f"{keyword} route {dest} blackhole{dist}"
    vlan_id = vlan_id_of_name(via, not_a_vlan)
    if vlan_id is not None:
        return f"{keyword} route {dest} vlan {vlan_id}{dist}"
    if via:
        why = (
            f"goes out {_as_the_device_writes(via)}, and AOS-S names only an "
            f"address, a VLAN or a null route as a next hop"
        )
    else:
        why = "names no next hop"
    return _route_review(route, why)


def _route_review(route: Any, why: str) -> str:
    return "; review: " + review(
        f"static route {route.destination} {why}; not written"
    )


#: Each canonical SNMPv3 authentication protocol AOS-S has a keyword for,
#: as ``snmpv3 user`` names it after ``auth``: ``md5`` and ``sha`` (SHA-1)
#: (Aruba, AOS-S Management and Configuration Guide, ``snmpv3 user``; the
#: grammar the parser was written from, observed on 2930F and 3810M).
#: The syntax names no SHA-2.
_SNMPV3_AUTH = {"md5": "md5", "sha": "sha"}

#: Each canonical SNMPv3 privacy protocol AOS-S has a keyword for, after
#: ``priv``: ``des`` and ``aes`` (AES-128).  The guide says that
#: non-standard algorithms such as 3-DES are not supported, and names no
#: AES-192.  AES-256 is listed for SNMPv3 from 16.10.0011, but the syntax
#: line names no keyword for it, so no user of it is written either.
_SNMPV3_PRIV = {"des": "des", "aes": "aes", "aes128": "aes"}

#: The groups an SNMPv3 user can be put in on AOS-S.  The switch's groups
#: and views are predefined, eight of them, four for SNMPv3 users, and none
#: can be added or changed (Aruba, AOS-S 16.10 and 16.11 Management and
#: Configuration Guide, "Group access levels"; the HP ProCurve guides print
#: the same table, these four names in lower case).
_SNMPV3_GROUPS = ("managerpriv", "managerauth", "operatorauth", "operatornoauth")


def binds_snmpv3_group(user, source_vendor: str) -> bool:
    """Whether *user*'s group is written as an ``snmpv3 group`` line.

    Only a group of the switch's own (:data:`_SNMPV3_GROUPS`, in any letter
    case), and only from AOS-S: a group another platform names
    ``managerpriv`` is the operator's, and reads what that platform gives
    it, not the view of the AOS-S group of that name.
    """
    return (
        source_vendor == "aruba_aoss"
        and user.group.lower() in _SNMPV3_GROUPS
    )


#: The group a user from another platform is put in, for what its source
#: group grants it (``group_access``) and the level of the line written
#: for it (:func:`_written_level`).  What each group grants (Aruba, AOS-S 16.10
#: and 16.11 Management and Configuration Guide, "Group access levels",
#: the table of predefined groups and the views listed after it):
#: ``managerpriv`` and ``managerauth`` read the ManagerReadView (every
#: object) and write the ManagerWriteView (every object but
#: ``vacmContextTable``, ``vacmAccessTable`` and
#: ``vacmViewTreeFamilyTable``); ``operatorauth`` and ``operatornoauth``
#: read the OperatorReadView (every object but ``icfSecurityMIB``,
#: ``hpSwitchIpTftpMode``, those three tables, ``usmUserTable`` and
#: ``snmpCommunityTable``) and write the DiscoveryView (the
#: ``samplingProbe`` MIB alone).  A ``managerpriv`` user must have
#: authentication and privacy, a ``managerauth`` or ``operatorauth``
#: user authentication; ``operatornoauth`` takes a user with neither,
#: and is the only group that does.
#:
#: A grant to read and write is put in the manager group of the user's
#: level with no line: no group of the switch writes the three VACM
#: tables, nor can one be added, so the ManagerWriteView is all the
#: switch lets any user write, as ``access-level rw`` is on AOS-CX.  No
#: group reads every object and writes nothing, so a grant to read is
#: put in the operator group of the user's level, which reads less and
#: writes the ``samplingProbe`` MIB, and is said.  So is a user with no
#: authentication, which only ``operatornoauth`` takes.
_SNMPV3_GROUP_GRANTING = {
    ("read-write", "priv"): "managerpriv",
    ("read-write", "auth"): "managerauth",
    ("read-write", "noauth"): "operatornoauth",
    ("read", "priv"): "operatorauth",
    ("read", "auth"): "operatorauth",
    ("read", "noauth"): "operatornoauth",
}

#: What an operator group grants, as a sentence says it.
_OPERATOR_GRANTS = (
    "reads every object but the security MIB, the TFTP mode, the USM "
    "user table, the community table and the VACM tables, and writes "
    "the samplingProbe MIB"
)


def _written_level(user) -> str:
    """The level of the ``snmpv3 user`` line written for *user*: it
    names a protocol only where the user has one, so a key with no
    protocol gives it no level."""
    if user.auth_protocol and user.priv_protocol:
        return "priv"
    return "auth" if user.auth_protocol else "noauth"


def snmpv3_group_granting(user, source_vendor: str) -> str:
    """The group of the switch a user from another platform is put in,
    for what its source group grants it (:data:`_SNMPV3_GROUP_GRANTING`),
    or ``""`` where it is put in none: a user from AOS-S (its own group
    is bound as it was, :func:`binds_snmpv3_group`), and a user whose
    group grants it nothing, or whose grant the tree does not state.
    """
    if source_vendor == "aruba_aoss":
        return ""
    return _SNMPV3_GROUP_GRANTING.get((user.group_access, _written_level(user)), "")


def snmpv3_group_said(user, source_vendor: str) -> str | None:
    """The review line written beside *user*'s group, or ``None`` where
    the output gives the user what the source does: a group of the
    switch's own, bound (:func:`binds_snmpv3_group`); an AOS-S user in no
    group, as it was; and a user from another platform whose group
    reads and writes, put in a manager group
    (:data:`_SNMPV3_GROUP_GRANTING`).

    Any other user is said, with the four groups: one whose group
    reads, put in an operator group, which reads less and writes the
    ``samplingProbe`` MIB; one with no authentication, which only
    ``operatornoauth`` takes; and one put in no group -- its source
    group is not one of the switch's, or grants it nothing, or the tree
    states no grant of it -- since what the switch gives a user in no
    group is not in HPE's guide.  Up to 0.8.2 the source's group was
    written by its name, a group the switch does not have.
    """
    if binds_snmpv3_group(user, source_vendor):
        return None
    if source_vendor == "aruba_aoss" and not user.group:
        return None
    place = (
        f"snmpv3 group {user.group} user {user.name}" if user.group
        else f"snmpv3 user {user.name}"
    )
    groups = f"AOS-S has four SNMPv3 groups, {', '.join(_SNMPV3_GROUPS)}, and no way to add one"
    granting = snmpv3_group_granting(user, source_vendor)
    if granting in ("managerpriv", "managerauth"):
        return None
    if granting:
        grant = (
            "read access to every object" if user.group_access == "read"
            else "read and write access to every object"
        )
        why = (
            "none reads every object and writes nothing"
            if granting == "operatorauth" else
            "only operatornoauth takes a user with no authentication"
        )
        return review_line(
            place,
            f"the source's group grants it {grant}; {groups}, and {why}, "
            f"so it is in {granting}, which {_OPERATOR_GRANTS}; check what "
            f"it may read and write",
        )
    if user.group_access == V3_NO_ACCESS:
        return review_line(
            place,
            f"the source's group grants it no access; {groups}, each "
            f"granting some, so this user is in none, and what the switch "
            f"gives a user in no group is not established; check what it "
            f"may read",
        )
    return review_line(
        place,
        f"{groups}, so this user is in none; put it in the one that "
        f"gives the access it had on the source, on the target",
    )


def refuses_snmpv3_user(user, source_vendor: str) -> bool:
    """Whether an SNMPv3 user is written as a review line in place of
    the user, because a key of it cannot be used on AOS-S
    (:mod:`netcanon.migration._usm_keys`).

    The renderer asks it, and the codec's
    :meth:`~netcanon.migration.codecs.base.CodecBase.refuses_snmpv3_user`
    asks it of the same tree for the job's warning.
    """
    return bool(user.auth_protocol or user.priv_protocol) and not user_usm_is_migratable(
        user, source_vendor, "aruba_aoss",
    )
