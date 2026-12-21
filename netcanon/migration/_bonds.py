"""A LAG is written as what the ports it faces are configured for.

What a LAG's ``mode`` (:class:`~netcanon.migration.canonical.intent.CanonicalLAG`)
decides on the wire is what the PEER has to be: an LACP partner, a static
aggregate of its own, or nothing at all.  The tree holds four values:

==================  ==================================================
``active``          LACP, active.
``passive``         LACP, passive.
``static``          A static aggregate: no LACP, frames hashed over
                    every member, and the peer's ports grouped as an
                    aggregate of their own (Cisco ``mode on``).
``active-backup``   A bond that needs no aggregate on its peer: Linux
                    ``active-backup``, FreeBSD ``failover`` and a
                    FortiOS redundant interface, which send through
                    one port at a time, and Linux ``balance-tlb`` and
                    ``balance-alb``, which balance what they send
                    without the switch's help.
==================  ==================================================

Every switch parser reads ``static`` from the platform's static aggregate:
``channel-group ... mode on``, an AOS-S ``trunk``, an AOS-CX ``interface
lag`` with no ``lacp mode``, a Junos ``ae`` with no ``lacp``.  The hosts
that bond ports have both kinds, and the
kernel documentation says which is which: "The active-backup, balance-tlb
and balance-alb modes do not require any specific configuration of the
switch", while balance-rr, balance-xor and broadcast "generally require
that the switch have the appropriate ports grouped together" (Linux
bonding, Switch Configuration).  FreeBSD's ``failover`` sends through one
port and by default accepts what arrives on that port only; its
``loadbalance`` and ``fec`` are "a static setup" (lagg(4)).  FortiOS has
both as well: an aggregate's ``lacp-mode static``, and a redundant
interface (``set type redundant``), in which "traffic only goes over one
interface at any time" (FortiOS Administration Guide, "Aggregation and
redundancy").

Up to 2026-11 the RouterOS, VyOS and OPNsense parsers read the two kinds
as one value, ``static``, and their renderers wrote that value as a bond
that needs no aggregate: ``active-backup``, ``failover``, and on VyOS no
``mode`` line at all, which is ``802.3ad`` (VyOS's default).  A switch's
static port-channel came out on a router as a bond that drops what its
peer hashes onto the second port, in jobs that said ``completed``.

The rule
--------
A parser reads a bond that needs no aggregate on its peer as
``active-backup``, and every other bond without LACP as ``static``.  A
renderer writes ``static`` as its platform's static aggregate
(RouterOS ``balance-xor``, VyOS ``xor-hash``, OPNsense ``loadbalance``,
FortiOS ``lacp-mode static``) and ``active-backup`` as its own form of
it where it has one (FortiOS: a redundant interface)
(:attr:`~netcanon.migration.codecs.base.CodecBase.active_backup_written_as`).
A switch has no bond of that kind: it writes the LAG as a static
aggregate, which its peer then has to be configured as, with a review
line beside it (:func:`active_backup_review`) and a warning in the job
(:func:`active_backup_warnings`), for a LAG whose members it writes
into the aggregate
(:meth:`~netcanon.migration.codecs.base.CodecBase.aggregate_written_for`).

How a LAG spreads its traffic
-----------------------------
``mode`` says what the peer has to be; ``balancing`` says how this end
shares what it sends among the members, where the LAG's kind leaves a
choice.  An aggregate sends each flow down one member, chosen by a
hash of its headers, unless it says otherwise (``hash``), and so does
every switch's LAG.  The hosts that bond ports have more (Linux
bonding, Bonding Driver Options; lagg(4)):

=========================  ============================================
``round-robin``            A static aggregate that sends each frame on
                           the next member: Linux ``balance-rr`` (the
                           RouterOS default), VyOS ``round-robin``,
                           FreeBSD ``roundrobin``.
``broadcast``              A static aggregate that sends every frame
                           on every member.
``transmit-load-balance``  An active-backup bond that spreads what it
                           sends by each member's load, and receives on
                           one: Linux ``balance-tlb``.
``adaptive-load-balance``  The same, receiving on every member as
                           well: Linux ``balance-alb``.
=========================  ============================================

Up to 0.8.2 the tree had no such value: RouterOS ``balance-rr`` and
``broadcast`` came back ``balance-xor``, and ``balance-tlb`` and
``balance-alb`` came back ``active-backup`` (VyOS and OPNsense the
same).  The RouterOS, VyOS and OPNsense codecs read and write it from
one table each, keyed by mode and balancing (:func:`bond_word`);
OPNsense has no bond of the last two, and writes them ``failover``.
Every other codec writes a LAG as its ``mode`` says, and declares
``/lags/lag/balancing`` lossy (:data:`BALANCING_NOT_WRITTEN`).
"""

from __future__ import annotations

from collections.abc import Iterable

#: The tree's word for a bond whose peer needs no aggregate.
ACTIVE_BACKUP = "active-backup"

#: The tree's words for how a LAG spreads its traffic
#: (``CanonicalLAG.balancing``); the first is every LAG's unless it
#: says otherwise.
HASH = "hash"
ROUND_ROBIN = "round-robin"
BROADCAST = "broadcast"
TRANSMIT_LOAD_BALANCE = "transmit-load-balance"
ADAPTIVE_LOAD_BALANCE = "adaptive-load-balance"

#: Why a codec that writes a LAG as its mode says declares its
#: balancing lossy.
BALANCING_NOT_WRITTEN = (
    "How a LAG spreads its traffic beyond hashing is written by "
    "RouterOS and VyOS (OPNsense: round-robin and broadcast).  Here "
    "a static aggregate that takes turns over its members or sends "
    "on every one is written as a static aggregate, which hashes, "
    "and a bond that balances what it sends without its peer (Linux "
    "balance-tlb, balance-alb) as this platform writes an "
    "active-backup bond."
)

#: Which headers a LAG hashes its traffic on, where the LAG's own
#: stanza states it -- AOS-CX ``hash``, IOS XR ``bundle
#: load-balancing hash``, FortiOS ``set algorithm``, RouterOS
#: ``transmit-hash-policy``, VyOS ``hash-policy``.  The tree has no
#: field for it, so the parser says the line in a row
#: (:func:`hash_not_read_row`), and the target hashes by its own
#: default.  Up to 0.8.2 those five parsers left it out and said
#: nothing.  A setting of the whole switch (IOS-XE ``port-channel
#: load-balance`` and the like) is in the rows a parser makes for a
#: line it does not read.
HASH_NOT_READ = (
    "{count} LAG(s) ({names}) state which headers they hash their "
    "traffic on, which is not translated: the target hashes by its "
    "own default"
)

#: How many LAGs a row names; the rest are counted.
_NAMED_IN_A_ROW = 3


def bond_word(
    words: dict[tuple[str, str], str], mode: str, balancing: str
) -> str | None:
    """The word a platform writes for a LAG of *mode* and *balancing*.

    Args:
        words: The platform's table, keyed by (mode, balancing).
        mode: The LAG's ``mode``.
        balancing: The LAG's ``balancing``.

    Returns:
        The platform's word for the pair, or where it has none, its
        word for the mode with :data:`HASH` (a balancing the platform
        cannot say is written as its plain bond of that mode, and
        its matrix says so); ``None`` where it has neither.
    """
    return words.get((mode, balancing)) or words.get((mode, HASH))


def hash_not_read_row(head: str, lags: Iterable[str]) -> str:
    """The row of ``dropped_tier3_sections`` for the LAGs whose own
    stanza states which headers they hash on (:data:`HASH_NOT_READ`).

    Args:
        head: The words of the line, as the platform writes them.
        lags: The LAGs that state it, in the order they were met.

    Returns:
        One row: *head*, the first few LAGs and how many there
        are, never the value.
    """
    names = list(lags)
    shown = ", ".join(names[:_NAMED_IN_A_ROW])
    if len(names) > _NAMED_IN_A_ROW:
        shown += ", ..."
    return f"{head}: " + HASH_NOT_READ.format(count=len(names), names=shown)


def active_backup_review(lag_name: str) -> str:
    """The text of the review line a target with no active-backup bond
    writes beside such a LAG, without the target's comment marker.

    Args:
        lag_name: The LAG's name as the output writes it.

    Returns:
        One line, beginning ``review:``.
    """
    return (
        f"review: {lag_name} is a bond in the source that needs no "
        "aggregate of its peer ports (active-backup or the like); this "
        "platform has no such bond, and it is written as a static "
        "aggregate, which its peer must be configured as"
    )


def active_backup_warnings(lags: Iterable[object]) -> list[str]:
    """The job's warnings for each active-backup LAG a target writes as
    a static aggregate.

    Args:
        lags: The tree's LAGs (records with ``name`` and ``mode``).

    Returns:
        One sentence for each LAG whose mode is :data:`ACTIVE_BACKUP`.
    """
    return [
        f"LAG {getattr(lag, 'name', '')}: a bond in the source that "
        "needs no aggregate of its peer ports (active-backup or the "
        "like); the target has no such bond, and it is written as a "
        "static aggregate, which its peer must be configured as."
        for lag in lags
        if getattr(lag, "mode", None) == ACTIVE_BACKUP
    ]
