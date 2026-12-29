"""An entry a config states twice is one entry.

A config states a thing twice when it is merged by hand from two
printouts, or pasted with a stanza in it twice.  The device reads the
second as the first: ``ip route 0.0.0.0/0 192.0.2.1`` entered twice is
one route, an address configured twice on an interface is one
address, and ``ntp server 192.0.2.123`` entered again is the same
server.  Most parsers made an entry of each statement, so the tree
held two equal entries, and every target wrote what the tree held:
the route twice; the address a second time (on IOS-XE as a SECONDARY
address of itself); one time server at two priorities on AOS-S, which
takes three, so that a server stated twice could leave another out;
one RADIUS server as two on FortiOS; an interface twice, which the
AOS-S renderer reports as a collision.  Measured by writing each
stanza of the committed configurations twice, in place, onto every
codec.

:func:`each_entry_once` takes out of every list of the tree, at any
depth, each entry equal to one before it, keeping the first where it
stands and the order of the rest.  Equal means equal in every field --
a priority, a port, a name -- so that in an ordered list (servers
tried in turn) what is taken out is an entry the one before it
shadows, and nothing moves.  (Access lists and policies, whose
entries carry sequence numbers, are Tier-3 and not in the tree.)  Two records of
one name that state different things are left to the rule for their
kind (a VRF's is :mod:`._routing_instances`), and so is what stands
between them: a record of a kind a later statement restates (an
interface by its name, a route by its table, destination and next
hop: :data:`WHICH`) is taken out only where the latest record of the
same thing before it is equal to it.  Three statements of one route
that say one distance, another and the first again are kept as they
are: folded into the first, they would end on the second, where the
device ends on the third.  (The stanzas of one interface were such
records too, until the CLI parsers read them as one:
:mod:`.codecs._one_interface`.)

:func:`each_entry_once_said` applies it where every parse ends
(``CodecBase.parse``, after the tree is counted against the limits:
the count is of what the parser made) and says it: one row of
``dropped_tier3_sections`` names each place that held an entry twice
and how many were taken out, never a value, for a config that states
a thing twice is a quirk of the source the operator should see.  It
is applied to no tree after the parse: there, equal entries are made
by an operator's map (two ports given one name), and the checks that
report such a map read the tree as the map made it.  It is a parse's,
so an OUTPUT parsed again is folded as well: a renderer that wrote an
entry twice reads back as having written it once, and a check that
has to see such a renderer reads the text.

Two lists keep what they hold: the rows of what was not translated
(``dropped_tier3_sections``) and the groups a Junos config applies, in
its order (``apply_groups``).  A mapping is not read: ``raw_sections``
and ``group_content`` are text.

Guarded by ``tests/unit/migration/test_an_entry_stated_twice.py``.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from .limits import ticked

#: Lists whose entries are kept as they are, two equal ones included.
KEPT_AS_THEY_ARE = frozenset({"dropped_tier3_sections", "apply_groups"})

#: The fields that say WHICH thing a record is, for each kind of record
#: a later statement restates: a stanza that names a port again, a
#: route entered again with another distance.  A record of such a kind
#: is taken out only where the latest record of the same thing before
#: it is equal to it, so that what the output states last of a thing
#: is what the source states last.  A kind not here is a thing in
#: every field: a record equal to any before it is taken out.  An
#: identity drawn too narrow folds less, and never folds wrongly.
WHICH: dict[str, tuple[str, ...]] = {
    "CanonicalInterface": ("name",),
    "CanonicalVlan": ("id",),
    "CanonicalLAG": ("name",),
    "CanonicalLocalUser": ("name",),
    "CanonicalSNMPv3User": ("name",),
    "CanonicalSNMPCommunity": ("community",),
    "CanonicalRADIUSServer": ("host", "auth_port", "acct_port"),
    "CanonicalVRRPGroup": ("group_id",),
    "CanonicalVxlan": ("vlan_id",),
    "CanonicalRoutingInstance": ("name",),
    "CanonicalStaticRoute": ("vrf", "destination", "gateway", "interface"),
}


def _once(entries: list) -> tuple[list, int]:
    """*entries* with each entry equal to one before it taken out, and
    how many were.

    A record is compared by its ``repr``, which holds every field.
    Only the hash of each is kept, and the text of an earlier entry is
    made again where two hashes meet: a set of the texts would hold
    the whole list a second time, in a list of tens of thousands of
    interfaces.  A record of a kind in :data:`WHICH` is compared with
    the latest record kept of the same thing alone; two things whose
    hashes meet are then one thing, which folds less.
    """
    if len(entries) < 2:
        return entries, 0
    if all(isinstance(entry, (str, int)) for entry in entries):
        kept = list(dict.fromkeys(entries))
        return kept, len(entries) - len(kept)
    at_hash: dict[int, list[int]] = {}
    kept = []
    for entry in ticked(entries):
        text = repr(entry)
        fields = WHICH.get(type(entry).__name__)
        which = text if fields is None else repr([getattr(entry, f) for f in fields])
        earlier = at_hash.setdefault(hash(which), [])
        if any(repr(kept[index]) == text for index in earlier):
            continue
        if fields is not None:
            # Only the latest record of the thing is compared.
            earlier.clear()
        earlier.append(len(kept))
        kept.append(entry)
    return kept, len(entries) - len(kept)


def each_entry_once(record: Any, where: dict[str, int] | None = None, at: str = "") -> int:
    """Take out of every list of *record*, at any depth, each entry
    equal to one before it (in place).  The entries of a list are made
    so first, so that two records that differ only by an entry stated
    twice are equal when their own list is read.

    Args:
        record: A tree a parser made, or any record of one.
        where: Given, it is told how many entries were taken out of
            each place, by the path of field names (``static_routes``,
            ``interfaces.ipv4_addresses``) -- no index and no value.
        at: The path of *record* itself.

    Returns:
        How many entries were taken out.
    """
    if not isinstance(record, BaseModel):
        return 0
    taken = 0
    for field in type(record).model_fields:
        if field in KEPT_AS_THEY_ARE:
            continue
        value = getattr(record, field)
        path = f"{at}.{field}" if at else field
        if isinstance(value, BaseModel):
            taken += each_entry_once(value, where, path)
        elif isinstance(value, list) and value:
            if isinstance(value[0], BaseModel):
                for entry in ticked(value):
                    taken += each_entry_once(entry, where, path)
            kept, gone = _once(value)
            if gone:
                setattr(record, field, kept)
                taken += gone
                if where is not None:
                    where[path] = where.get(path, 0) + gone
    return taken


def stated_twice_row(where: dict[str, int]) -> list[str]:
    """The row of ``dropped_tier3_sections`` that says where the config
    stated an entry again: each place by its path, and how many.

    Args:
        where: What :func:`each_entry_once` was told.

    Returns:
        One row, or none where nothing was taken out.
    """
    if not where:
        return []
    places = ", ".join(f"{path}: {count}" for path, count in where.items())
    return [
        f"stated twice: {sum(where.values())} entry(ies) equal in every field "
        f"to one stated before ({places}): the device holds each once, and "
        "each is written once"
    ]


def each_entry_once_said(tree: Any) -> int:
    """:func:`each_entry_once` over *tree*, and its row added to the
    tree's ``dropped_tier3_sections``.

    Args:
        tree: The tree a parser made.

    Returns:
        How many entries were taken out.
    """
    where: dict[str, int] = {}
    taken = each_entry_once(tree, where)
    rows = getattr(tree, "dropped_tier3_sections", None)
    if taken and isinstance(rows, list):
        rows.extend(stated_twice_row(where))
    return taken
