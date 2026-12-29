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

So a name is one record's, whatever its type, and a VLAN's EVPN
instance (type ``mac-vrf``: the ``vlan <id>`` block of an EOS ``router
bgp``) needs one that no VRF has.  EOS gives it none of its own; it is
called after its VLAN, and a VLAN is often called after its VRF.  Up to
0.8.2 the two were then one record, of type ``mac-vrf``, with the VRF's
route distinguisher and the route targets of both: the VRF was in no
output, and nothing said so.  :func:`name_vlan_instances` gives the
names and :func:`vlan_of_an_instance` reads the VLAN back from one.

Guarded by ``tests/unit/migration/test_a_vrf_stated_twice.py`` and
``test_a_vrf_and_a_vlan_of_one_name.py``.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from .limits import ticked

if TYPE_CHECKING:
    from .codecs.base import CodecBase

#: The name of a VLAN's EVPN instance that is not called after its VLAN:
#: the VLAN's id.  Zeros before it keep it from a VRF or a VLAN that is
#: called so.
_BY_ITS_ID = re.compile(r"VLAN0*([1-9][0-9]{0,3})")


def vlan_of_an_instance(name: str, vlan_by_name: Mapping[str, int]) -> int | None:
    """The VLAN whose EVPN instance is called *name*
    (:func:`name_vlan_instances`), or ``None`` where no VLAN of the
    config has the name and it states no VLAN id.

    Args:
        name: The name of an instance of type ``mac-vrf``.
        vlan_by_name: The id of each VLAN that has a name.
    """
    if name in vlan_by_name:
        return vlan_by_name[name]
    by_id = _BY_ITS_ID.fullmatch(name)
    if by_id is None or int(by_id[1]) > 4094:
        return None
    return int(by_id[1])


def vlan_instances(tree: Any) -> list[tuple[int, Any]]:
    """The EVPN instance of each VLAN of *tree* that has one, with the
    VLAN's id.

    An instance an interface is in is not one: Junos calls a MAC-VRF
    what it likes, puts interfaces in it, and one can hold several
    VLANs, so a name it shares with a VLAN says nothing of the others.
    """
    vlan_by_name = {vlan.name: vlan.id for vlan in ticked(tree.vlans) if vlan.name}
    has_members = {iface.vrf for iface in ticked(tree.interfaces)}
    found = []
    for record in ticked(tree.routing_instances):
        if record.instance_type != "mac-vrf" or record.name in has_members:
            continue
        vid = vlan_of_an_instance(record.name, vlan_by_name)
        if vid is not None:
            found.append((vid, record))
    return found


def mac_vrfs_of_no_vlan(tree: Any) -> list[str]:
    """The names of the MAC-VRFs of *tree* that state a route
    distinguisher or a route target and that no VLAN is called after
    (:func:`vlan_of_an_instance`).

    EOS states the three under ``vlan <id>`` and has no place for those
    of such an instance.  The walker, the EOS matrix and the cross-mesh
    table read which instances those are here.
    """
    stating = [
        record.name for record in ticked(tree.routing_instances)
        if record.instance_type == "mac-vrf"
        and (record.route_distinguisher or record.rt_imports or record.rt_exports)
    ]
    if not stating:
        return []
    vlan_by_name = {vlan.name: vlan.id for vlan in ticked(tree.vlans) if vlan.name}
    return [name for name in stating if vlan_of_an_instance(name, vlan_by_name) is None]


def without_vrfs_kept_apart(tree: Any, target: CodecBase) -> Any:
    """*tree* without the record of a VRF that is the management port's
    alone, for a platform that keeps that port apart by itself.

    Nothing is lost with such a record: what the VRF does for the port, the
    platform does with none.  Whatever else the VRF holds is lost, and the
    record is then left: a route, another interface, a type-5 route, or any
    field of its own beside its name.

    Args:
        tree: The tree a job is validated on.  It is not changed.
        target: The codec that renders it, which says which port its
            platform keeps apart (``keeps_apart``).

    Returns:
        *tree* itself where there is no such record.
    """
    if not getattr(tree, "routing_instances", None):
        return tree
    holds_more = {i.vrf for i in ticked(tree.interfaces) if not target.keeps_apart(i.name)}
    holds_more.update(route.vrf for route in ticked(tree.static_routes))
    holds_more.update(route.vrf for route in ticked(tree.evpn_type5_routes))
    alone = {i.vrf for i in ticked(tree.interfaces)} - holds_more
    kept = [
        record for record in ticked(tree.routing_instances)
        if record.name not in alone or record != type(record)(name=record.name)
    ]
    if len(kept) == len(tree.routing_instances):
        return tree
    return tree.model_copy(update={"routing_instances": kept})


def name_vlan_instances(tree: Any, of_vlan: Mapping[int, Any]) -> None:
    """Give the EVPN instance of each VLAN of *of_vlan* its name: the
    VLAN's, or ``VLAN<id>`` where the VLAN has none, where another VLAN
    is called the same, or where a VRF is.

    Args:
        tree: The tree, whose VLANs, interfaces and routes are read.  A
            VRF that only an interface or a route names is one too.
            An interface is in none of *of_vlan*.
        of_vlan: A record of ``tree.routing_instances`` by its VLAN's
            id.  Its name is set; no other record is changed.
    """
    named: dict[int, str] = {}
    for vlan in ticked(tree.vlans):
        named.setdefault(vlan.id, vlan.name)
    often = Counter(name for name in named.values() if name)
    to_name = {id(record) for record in of_vlan.values()}
    others = {
        record.name for record in ticked(tree.routing_instances) if id(record) not in to_name
    }
    others.update(iface.vrf for iface in ticked(tree.interfaces))
    others.update(route.vrf for route in ticked(tree.static_routes))
    others.update(route.vrf for route in ticked(tree.evpn_type5_routes))
    taken = others | set(often)
    for vid, record in ticked(of_vlan.items()):
        name = named.get(vid, "")
        if not name or often[name] > 1 or name in others:
            name = f"VLAN{vid}"
            while name in taken:
                name = f"VLAN0{name[4:]}"
        taken.add(name)
        record.name = name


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
