"""One record for each name of a routing instance.

A config can state a VRF in more than one stanza: a hand-merged config
writes ``vrf context A`` twice, and the device enters the same VRF each
time.  Four parsers made a record of each stanza (EOS, IOS-XE CLI,
IOS XR and NX-OS), and two renderers write what belongs to a VRF under
each record of its name -- NX-OS its static routes, Junos its
interfaces.  So two stanzas of one VRF wrote each of its routes twice,
and a config that wrote one short stanza two thousand times held more
than 600 MB to render, from 0.4 MB of text.

:func:`one_record_per_name` makes the records of a name one record, in
the order they stand: a value a later record states replaces the one
before it, as the lines are read in order, and a list holds the
entries of both, each once.  Where two stanzas state different
values for one setting, a platform that refuses to change that
setting in place keeps the earlier one, and the later is written: a
known limitation (such a config is worth reading again).  It is applied at the boundary every
parse crosses (``CodecBase.parse``), so that the tree a parser returns
holds each name once, and again before every render
(:func:`with_one_record_per_name`), since a map of the operator's can
give two VRFs one name and a caller can hand a renderer any tree.  A
record with no name is left as it is: nothing says which VRF it is.

Guarded by ``tests/unit/migration/test_a_vrf_stated_twice.py``.
"""

from __future__ import annotations

from typing import Any

from .limits import ticked


def _joined(first: list, then: list) -> list:
    """The entries of *first* and then of *then*, each once."""
    kept: dict[Any, Any] = {}
    for item in ticked((*first, *then)):
        key = item if isinstance(item, (str, int)) else repr(item)
        kept.setdefault(key, item)
    return list(kept.values())


def _combined(first: Any, then: Any) -> Any:
    """*first* with what *then* states: a value *then* states (one
    that is not its field's default) replaces *first*'s, and a list
    holds the entries of both, each once."""
    update: dict[str, Any] = {}
    for field, info in type(first).model_fields.items():
        later = getattr(then, field)
        if isinstance(later, list):
            if later:
                update[field] = _joined(getattr(first, field), later)
        elif later != info.get_default(call_default_factory=True):
            update[field] = later
    return first.model_copy(update=update)


def one_record_per_name(instances: list) -> list | None:
    """*instances* with the records of each name made one record.

    Args:
        instances: A tree's ``routing_instances``.

    Returns:
        A new list, each name in it once, at the place of its first
        record; or ``None`` where no name is held by two records, so
        that a caller changes nothing.  No record of *instances* is
        changed: a record made of two is a new one.
    """
    names: set[str] = set()
    for record in ticked(instances):
        if record.name in names:
            break
        if record.name:
            names.add(record.name)
    else:
        return None
    merged: list = []
    at: dict[str, int] = {}
    for record in ticked(instances):
        if not record.name or record.name not in at:
            if record.name:
                at[record.name] = len(merged)
            merged.append(record)
            continue
        merged[at[record.name]] = _combined(merged[at[record.name]], record)
    return merged


def with_one_record_per_name(tree: Any) -> Any:
    """*tree*, or a copy of it whose routing instances hold each name
    once (:func:`one_record_per_name`).  *tree* itself is not changed.
    """
    instances = getattr(tree, "routing_instances", None)
    merged = one_record_per_name(instances) if instances else None
    if merged is None or not hasattr(tree, "model_copy"):
        return tree
    return tree.model_copy(update={"routing_instances": merged})
