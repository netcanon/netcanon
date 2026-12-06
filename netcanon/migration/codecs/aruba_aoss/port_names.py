"""
Aruba AOS-S port-name classification + formatting.

Pure functions — no parser / renderer state — extracted from
``codec.py`` so the cross-vendor orchestrator in
:mod:`netcanon.migration.canonical.port_names` can import the
translation primitives directly without pulling in the parse/
render machinery.

AOS-S port-name forms handled here:

* ``24``       — standalone switch, port 24.
* ``1/24``     — stack or VSF member 1, port 24.
* ``1/A1``     — stack member 1, port 1 of flexible module A
                 (A / B / C / ...): 2920 / 2930M / 3810M, and 5400R
                 line cards.  Never a 2930F, which has no module slot.
* ``Trk1``     — LAG (case-insensitive: forums vary between
                 ``Trk1`` and ``trk1``).

AOS-S does NOT have:
    * Multi-part slot/module/port notation (Cisco's
      ``stack/module/port``).
    * Breakout ports.
    * Loopback interfaces.
    * Tunnel interfaces.
    * Separate SVI interface stanzas — see :mod:`._svi_absorption`.
      The parser names a VLAN's interface ``Vlan<id>`` all the same
      (for a VRRP group, a DHCP client, a route or a relay out of
      it), and that name is classified as the VLAN's interface.

Unrecognised names return ``kind="unknown"`` so the orchestrator
leaves the source name verbatim with a warning rather than
guessing a target name.
"""

from __future__ import annotations

import re

from ...canonical.port_names import PortIdentity

# ---------------------------------------------------------------------------
# Regex patterns — module-level so they compile once per import
# ---------------------------------------------------------------------------

#: LAG: ``trk<n>`` in any letter case.  The device prints ``trk1`` on
#: the ``trunk`` line that defines it and ``Trk1`` everywhere else; a
#: hand types either, or ``TRK1``.
_TRUNK_RE = re.compile(r"^trk(\d+)$", re.IGNORECASE)

#: Loopback: ``loopback<n>``, the name the parser gives ``interface
#: loopback <n>``.  AOS-S has loopbacks 0 to 7; three digits is room
#: enough for a number that is not one of them.
_LOOPBACK_RE = re.compile(r"^loopback(\d{1,3})$", re.IGNORECASE)

#: A VLAN's interface: ``Vlan<id>``, the name the parser gives the
#: interface of a VLAN that holds a VRRP group or a DHCP client, or
#: that a route or a relay goes out of.  AOS-S has no such stanza of
#: its own; a VLAN id is 1 to 4094.
_VLAN_RE = re.compile(r"^vlan(\d{1,4})$", re.IGNORECASE)


def trunk_number(name: str) -> str | None:
    """The digits of *name* if it is a trunk's, in any letter case."""
    trunk = _TRUNK_RE.fullmatch(name)
    return trunk.group(1) if trunk else None


def one_spelling(name: str) -> str:
    """*name* as the parsed tree spells it.

    AOS-S names have no letter case, and the device writes a LAG two
    ways itself.  The tree has one spelling for it: ``trk<n>``, what
    its ``trunk`` line says.  Any other name is returned as it is.
    """
    number = trunk_number(name)
    return name if number is None else f"trk{number}"

#: Stacked member with a letter-slot module: ``<stack>/<A-Z><port>``
#: (e.g. ``1/A1``, ``2/B24``).  The letter is a flexible-module slot,
#: so this form belongs to the backplane-stacked families that HAVE
#: one (2920 / 2930M / 3810M) and to chassis line cards (5400R).  A
#: 2930F has no module slot -- its uplinks continue the access
#: numbering (``49``..``52``, or ``1/49``..``1/52`` under VSF) -- and a
#: 6300M runs AOS-CX, which has no letter slots at all.
_STACKED_LETTER_RE = re.compile(r"^(\d+)/([A-Za-z])(\d+)$")

#: Stacked VSF plain: ``<stack>/<port>``.  Order matters — the
#: letter-slot pattern is tried first so ``1/A1`` doesn't greedily
#: match this one.
_STACKED_PLAIN_RE = re.compile(r"^(\d+)/(\d+)$")

#: Standalone switch: bare port number.
_STANDALONE_RE = re.compile(r"^(\d+)$")


def classify_port_name(name: str) -> PortIdentity:
    """Parse an Aruba AOS-S port name into a :class:`PortIdentity`.

    Pattern-match order is significant: trunk / letter-slot /
    stacked-plain / standalone.  Letter-slot must precede
    stacked-plain because ``1/A1`` would otherwise match the plain
    ``<digits>/<digits>`` pattern after anchor consumption if the
    plain pattern allowed letters.

    Args:
        name: Source-side port name as it appears in the AOS-S
            config (``24``, ``1/24``, ``1/A1``, ``Trk1``, ...).

    Returns:
        A populated :class:`PortIdentity`; ``kind="unknown"`` when
        no pattern matches so the orchestrator falls back to
        verbatim + warning.
    """
    stripped = name.strip()

    # Trunk (LAG) — case-insensitive.
    m = _TRUNK_RE.match(stripped)
    if m:
        return PortIdentity(
            kind="lag", index=int(m.group(1)), original=name
        )

    # A loopback, as the parser names ``interface loopback 1``.
    m = _LOOPBACK_RE.match(stripped)
    if m:
        return PortIdentity(
            kind="loopback", index=int(m.group(1)), original=name
        )

    # A VLAN's interface, as the parser names it.
    m = _VLAN_RE.match(stripped)
    if m and 1 <= int(m.group(1)) <= 4094:
        return PortIdentity(
            kind="svi", index=int(m.group(1)), original=name
        )

    # Stacked VSF with letter-slot uplink module (must precede the
    # plain stacked pattern — see _STACKED_PLAIN_RE docstring).
    m = _STACKED_LETTER_RE.match(stripped)
    if m:
        return PortIdentity(
            kind="physical",
            stack=int(m.group(1)),
            port=int(m.group(3)),
            subslot_letter=m.group(2).upper(),
            original=name,
        )

    # Stacked VSF plain: 1/24.
    m = _STACKED_PLAIN_RE.match(stripped)
    if m:
        return PortIdentity(
            kind="physical",
            stack=int(m.group(1)),
            port=int(m.group(2)),
            original=name,
        )

    # Standalone: bare port number.
    m = _STANDALONE_RE.match(stripped)
    if m:
        return PortIdentity(
            kind="physical",
            port=int(m.group(1)),
            original=name,
        )

    return PortIdentity(kind="unknown", original=name)


def physical_port_name(*, member: int | None, slot: str, port: int) -> str:
    """Compose the name AOS-S gives a physical port.

    This is the AOS-S naming GRAMMAR, written down once:
    ``[member "/"] [slot-letter] port-number``.  It is used by
    :mod:`netcanon.migration.device_models` to render a model's port
    inventory, and is deliberately separate from
    :func:`format_port_identity`, which guesses an AOS-S name from the
    shape of another vendor's name and does not know the model.

    * ``member`` is the stack / VSF member id, or ``None`` when the
      switch is not in stacking mode.  The segment is then ABSENT —
      not ``1/``: a standalone 2930F port is ``24``, the same port as
      a VSF member is ``1/24``, and a lone member need not be 1.
    * ``slot`` is the flexible-module or line-card letter (``A``), or
      ``""`` for the fixed front panel.  AOS-S has no numeric module
      segment; fixed ports simply have no letter.
    * ``port`` is 1-based.  On the fixed panel it runs straight on
      through built-in uplinks (``49``..``52`` on a 48-port 2930F);
      inside a lettered slot it restarts at 1.

    There is no media or speed prefix in an AOS-S port name.

    Args:
        member: Member id, or ``None`` outside stacking mode.
        slot: Slot letter, or ``""`` for the fixed panel.
        port: 1-based port number within the slot.

    Returns:
        The port name, e.g. ``24``, ``A1``, ``1/24``, ``1/A1``.

    Raises:
        ValueError: *port* or *member* is below 1, or *slot* is not
            empty or a single ASCII letter.
    """
    if port < 1:
        raise ValueError(f"AOS-S port numbers are 1-based; got {port}")
    if member is not None and member < 1:
        raise ValueError(f"AOS-S member ids are 1-based; got {member}")
    # ASCII only: ``str.isalpha`` admits letters whose upper-case form
    # is not one character (``"\u00df".upper()`` is ``"SS"``).
    if slot and not (len(slot) == 1 and slot.isascii() and slot.isalpha()):
        raise ValueError(
            f"an AOS-S slot is a single letter or empty; got {slot!r}"
        )
    token = f"{slot.upper()}{port}"
    return token if member is None else f"{member}/{token}"


def format_port_identity(identity: PortIdentity) -> str | None:
    """Render a :class:`PortIdentity` as an AOS-S port name.

    Collapses Cisco-style three-part notation by DROPPING the
    middle (module) digit when it's 0 — ``Gi1/0/24`` → ``1/24``.
    A member of 0 is written as member 1, as a port of 0 is written
    as port 1: AOS-S numbers both from 1.
    For non-zero middle digits (typically uplink modules on Cisco
    stack members) the caller gets a ``None`` return so the
    orchestrator emits a "review uplink mapping" warning rather
    than guessing the Aruba letter-slot mapping.

    Returns None for kinds AOS-S can't natively represent
    (tunnel, breakout, hw_aggregate, mgmt), for a loopback above 7, and for SVIs
    (see :mod:`._svi_absorption` — codepath 3 of 3).
    """
    if identity.kind == "physical":
        # Aruba can't represent a non-zero middle module digit —
        # C9300 ``Gi1/1/1`` is an uplink-module port that maps to
        # Aruba ``1/A1``/``1/B1`` only if the operator tells us
        # which letter; we don't know that from the source config
        # alone.  Bail with a warning.
        if identity.module and identity.module != 0:
            return None
        # Foreign-source port-zero handling (finding #15 in
        # user_smoke_findings.md).  Aruba's port-name space starts
        # at 1, but many source vendors use port=0 as the first
        # NIC instance:
        #
        # * OPNsense BSD device names — ``ixl0``, ``igb0``, ``em0``,
        #   ``ix0`` — every driver's first unit is 0.
        # * Cisco ``GigabitEthernet0/0`` — historically OOBM, but
        #   the wave-2 ``Mgmt-vrf`` cascade (commit ``56a4cde``)
        #   promotes it to ``kind="mgmt"`` when the source binds
        #   the interface to a management VRF, routing it through
        #   the mgmt branch (returns ``"oobm"``).  A Cisco Gi0/0
        #   without Mgmt-vrf binding lands here and collapses to
        #   Aruba ``"1"``; the render-side collision detector
        #   (commit ``7d93085``) catches duplicate emission at
        #   output time, so we degrade gracefully.
        #
        # FortiGate, MikroTik, Cisco, and Junos all accept port=0
        # similarly (FortiGate→``port1``, MikroTik→``sfp-sfpplus1``,
        # Cisco→``Gi0/0``, Junos→``xe-0/0/0``); Aruba's previous
        # ``port==0 → None`` short-circuit was the outlier and
        # silently dropped foreign-source LAN IPs (e.g. OPNsense
        # `<lan><if>ixl0</if><ipaddr>192.168.88.2</ipaddr>`).
        # Downstream branches already use ``identity.port or 1``,
        # which collapses both ``None`` and ``0`` to ``1``.
        if identity.subslot_letter:
            # 1/A1 style (uplink module).
            return (
                f"{identity.stack or 1}/"
                f"{identity.subslot_letter}{identity.port or 1}"
            )
        # AOS-S numbers stack and VSF members from 1 (the model
        # families: a 2930M stack is members 1-10, a 2930F fabric
        # 1-8), and :func:`physical_port_name` refuses a member below
        # 1.  A Junos FPC 0, an IOS XR slot 0 and an IOS-XE router's
        # slot 0 are the first of theirs, and are written on member 1
        # as port 0 is written as port 1.  A port of member 0 beside
        # the same port of member 1 then has one name, which the run
        # reports as two source names on one name of the output (the
        # job is ``partial``).  Up to 0.7.7 it was written ``0/<n>``,
        # a member AOS-S does not have, in a job that said
        # ``completed``.
        if identity.stack is not None:
            return f"{identity.stack or 1}/{identity.port or 1}"
        return str(identity.port or 1)
    if identity.kind == "lag":
        return f"Trk{identity.index or 1}"
    # SVI absorption — codepath 3 of 3.  See ._svi_absorption for
    # the full rule.  AOS-S has no ``interface Vlan<N>`` name-
    # space; the render path (codepath 2 in codec.py) emits L3
    # inside the VLAN stanza.  Returning None tells the cross-
    # vendor orchestrator "no port-name rewrite needed" —
    # suppressed from the rename modal's warning list via
    # ``ArubaAOSSCodec.absorbs_svi_into_vlan``.
    if identity.kind == "svi":
        return None
    # AOS-S has eight loopbacks, ``interface loopback <0-7>`` (Aruba
    # Basic Operation Guide for AOS-S 16.10, "Managing loopback
    # interfaces"), and each takes addresses of its own -- loopback 0
    # too: HPE gives up to 32 IPv4 addresses "on lo0 to lo7", and
    # configs the switch printed have ``interface loopback 0`` with an
    # address the operator gave it.  (Loopback 0 also holds the
    # switch's own 127.0.0.1, which is not printed.)  A loopback keeps
    # its number, so Loopback0 and Loopback1 stay two loopbacks; up to
    # 0.7.7 a 0 was written as 1, and the two were one.  Above 7 there
    # is no AOS-S name: ``None``, and the name is listed.
    if identity.kind == "loopback":
        idx = identity.index if identity.index is not None else 0
        if 0 <= idx <= 7:
            return f"loopback{idx}"
        return None
    # AOS-S OOBM is a separate top-level configuration block (NOT a
    # numbered interface).  See Aruba Management & Configuration
    # Guide for AOS-S 16.10, "Out-of-Band Management" chapter:
    # `oobm` opens the context, then `ip address <addr>/<mask>` and
    # `ip default-gateway <addr>` configure it.  Return the sentinel
    # "oobm" so the renderer recognises it and emits the top-level
    # block instead of an `interface oobm` stanza (which would be
    # invalid AOS-S syntax).  Stack-aware variants (`oobm / member
    # <id> / ip address ...`) are deferred until a real fixture
    # demands them.
    if identity.kind == "mgmt":
        return "oobm"
    # tunnel / breakout / hw_aggregate / virtual / unknown — AOS-S
    # has no native representation.
    return None
