"""What an IOS-XE NETCONF document states that no reader of the parser
takes, as rows of ``dropped_tier3_sections``.

The parser reads the first ``<interfaces>`` element of the document --
each OpenConfig interface's name, its ``<config>`` leaves, and the
addresses (and VRRP groups) of its sub-interfaces -- and the
``snmp-server`` container of the first native element (:mod:`.snmp`,
which gives its own rows) and its ``clock``'s ``timezone``
(:mod:`.clock`, the same).  Until these rows, anything else the
document stated was left out with nothing said: a switchport
(``<ethernet><switched-vlan>``), a LAG member's ``aggregate-id``, a
VLAN interface's ``<routed-vlan>`` addresses, and every native
element but SNMP (the host name, routing, users, VLANs).

Each element no reader takes is one row, by its path of tags and never
a value (:func:`.._tier3_detection.opnsense_element_row`); an element
below it is stood for by its row.  A ``<state>`` container is the
device's operational state, not its configuration, and has no row.
Where a reader takes the first (or the last) of several elements of
one name, each of the others is not read, and has the row.

None of these rows holds the job.  A static route is in one of them by
an element above it alone, so :mod:`.static_routes` has a row for it
that does.
"""

from __future__ import annotations

from typing import NamedTuple
from xml.etree import ElementTree as ET

from ..._tier3_detection import opnsense_element_row, unread_element_rows
from ...limits import tick, ticked
from .clock import timezone_of

#: The namespace the readers qualify the OpenConfig interface list by.
_NS_IF = "http://openconfig.net/yang/interfaces"


class _Takes(NamedTuple):
    """How a reader takes the children of one local name."""

    #: Only in the OpenConfig interfaces namespace (``el.find(_q(...))``),
    #: else in any.
    qualified: bool
    #: ``"all"``, ``"first"`` (``find`` and ``_first_child_by_tag``) or
    #: ``"last"`` (a loop that keeps the last it meets).
    pick: str
    #: The kind of element walked in turn; ``None`` for a leaf, or for a
    #: container whose reader says what it leaves out (a VRRP group,
    #: ``_vrrp_not_read`` in ``codec.py``).
    below: str | None


_ALL, _FIRST, _LAST = "all", "first", "last"

#: How deep the walk above what is read goes: an element at this depth
#: is a row of its own, whatever it holds.  A document is nested as
#: deep as its text says, and a walk that went on would make a path as
#: long for each row (a document of nested ``<native>`` elements, read
#: whole up to these rows, made one as long as the text for each).  A
#: configuration's own elements are a few levels down.
_DEEPEST = 16

#: For each kind of element a reader walks, what it takes of its
#: children by local name.  Mirrors ``parse`` and ``_parse_interface``
#: (``find`` / ``findall`` of qualified names), ``_parse_config``,
#: ``_parse_subinterface``, ``_parse_ipv4`` / ``_parse_ipv6``,
#: ``_parse_vrrp`` and what ``_iface_dict_to_canonical`` carries into
#: the tree, in ``codec.py``.
_TAKES: dict[str, dict[str, _Takes]] = {
    "interfaces": {"interface": _Takes(True, _ALL, "interface")},
    "interface": {
        "name": _Takes(True, _FIRST, None),
        "config": _Takes(True, _FIRST, "interface/config"),
        "subinterfaces": _Takes(True, _FIRST, "subinterfaces"),
    },
    "interface/config": {
        leaf: _Takes(False, _ALL, None)
        for leaf in ("name", "description", "enabled", "type", "mtu")
    },
    "subinterfaces": {"subinterface": _Takes(True, _ALL, "subinterface")},
    "subinterface": {
        "index": _Takes(True, _FIRST, None),
        "config": _Takes(True, _FIRST, "subinterface/config"),
        "vlan": _Takes(False, _FIRST, "subinterface/vlan"),
        "ipv4": _Takes(False, _LAST, "family"),
        "ipv6": _Takes(False, _LAST, "family"),
    },
    "subinterface/config": {
        leaf: _Takes(False, _ALL, None)
        for leaf in ("index", "description", "enabled")
    },
    "subinterface/vlan": {"config": _Takes(False, _FIRST, "subinterface/vlan/config")},
    "subinterface/vlan/config": {"vlan-id": _Takes(False, _FIRST, None)},
    "family": {"addresses": _Takes(False, _FIRST, "addresses")},
    "addresses": {"address": _Takes(False, _ALL, "address")},
    "address": {
        "ip": _Takes(False, _FIRST, None),
        "config": _Takes(False, _FIRST, "address/config"),
        "vrrp": _Takes(False, _FIRST, "vrrp"),
    },
    "address/config": {
        "ip": _Takes(False, _ALL, None),
        "prefix-length": _Takes(False, _ALL, None),
    },
    "vrrp": {"vrrp-group": _Takes(False, _ALL, None)},
}


def _local(tag: object) -> str:
    """The local name of an element's tag; ``""`` for a comment or a
    processing instruction, whose tag is not a string."""
    if not isinstance(tag, str):
        return ""
    return tag.rpartition("}")[2]


def _row(path: list[str], element: ET.Element) -> str:
    """The row of *element*, at *path*."""
    holds = len(element) > 0 or bool((element.text or "").strip())
    return opnsense_element_row(path, holds=holds)


def _states_only_that_the_family_is_on(family: ET.Element, config: ET.Element) -> bool:
    """Whether *config*, a family's ``<config>``, states nothing but
    ``<enabled>true</enabled>`` beside an address of the family: an
    address is how the parser takes a family to be on, so that much is
    read.  (With no address, an enabled IPv6 family is a link-local
    address of its own, which is not.)"""
    leaves = [child for child in config if _local(child.tag)]
    if not leaves or any(
        _local(leaf.tag) != "enabled" or (leaf.text or "").strip() != "true"
        for leaf in leaves
    ):
        return False
    return any(
        _local(addresses.tag) == "addresses"
        and any(_local(address.tag) == "address" for address in addresses)
        for addresses in family
    )


def _text_of(element: ET.Element | None, local: str) -> str | None:
    """The text of the first child of *element* named *local*, or
    ``None`` where there is none."""
    if element is None:
        return None
    for child in element:
        if _local(child.tag) == local:
            return child.text or ""
    return None


def _a_second_description(
    description: ET.Element, port: ET.Element | None, subinterface: ET.Element | None,
) -> bool:
    """Whether *description*, of a sub-interface's ``<config>``, is a
    second description of the port, which the parser does not take:
    sub-interface 0 is the port itself on IOS-XE, and the port's own
    description goes first (``_iface_dict_to_canonical``).  The same
    text twice is one description."""
    index = _text_of(subinterface, "index")
    if index is not None and index.strip() != "0":
        return False
    own = _text_of(_first(port, "config"), "description")
    return bool(own) and own != (description.text or "")


def _first(element: ET.Element | None, local: str) -> ET.Element | None:
    """The first child of *element* named *local*, or ``None``."""
    if element is None:
        return None
    return next((child for child in element if _local(child.tag) == local), None)


def _taken(element: ET.Element, kind: str) -> dict[int, str | None]:
    """The children of *element*, an element of *kind*, that its reader
    takes, by ``id``, each with the kind it is walked as."""
    taken: dict[int, str | None] = {}
    children = [child for child in element if _local(child.tag)]
    for local, takes in _TAKES[kind].items():
        matches = [
            child for child in children
            if _local(child.tag) == local
            and (not takes.qualified or child.tag == f"{{{_NS_IF}}}{local}")
        ]
        if takes.pick == _FIRST:
            matches = matches[:1]
        elif takes.pick == _LAST:
            matches = matches[-1:]
        for child in matches:
            taken[id(child)] = takes.below
    return taken


def _walk(
    element: ET.Element, kind: str, path: list[str], labels: dict[str, None],
    *, port: ET.Element | None = None, subinterface: ET.Element | None = None,
) -> None:
    """Put into *labels* the row of each child of *element*, an element
    of *kind* at *path*, that no reader takes, and walk the children a
    reader walks.  *port* and *subinterface* are the interface and the
    sub-interface the walk is in, where it is in one."""
    taken = _taken(element, kind)
    if kind == "interface":
        port = element
    elif kind == "subinterface":
        subinterface = element
    for child in ticked(element):
        local = _local(child.tag)
        if not local or local == "state":
            continue
        if (
            kind == "subinterface/config" and local == "description"
            and _a_second_description(child, port, subinterface)
        ):
            labels[_row([*path, local], child)] = None
            continue
        if id(child) in taken:
            below = taken[id(child)]
            if below is not None:
                _walk(
                    child, below, [*path, local], labels,
                    port=port, subinterface=subinterface,
                )
            continue
        if kind == "family" and local == "config" and _states_only_that_the_family_is_on(
            element, child,
        ):
            continue
        labels[_row([*path, local], child)] = None


def _holding(root: ET.Element, read: list[ET.Element]) -> set[int]:
    """The ``id`` of each element of *read* and of each element round
    one, up to *root*.

    One walk for all of them, in document order, that ends with the
    last.  It holds the elements round the one it is at, each with how
    many of its children are still to come, and no more.
    """
    wanted = {id(element) for element in read}
    holding: set[int] = set()
    left = len(wanted)
    around: list[ET.Element] = []
    to_come: list[int] = []
    for element in ticked(root.iter()):
        while to_come and not to_come[-1]:
            to_come.pop()
            around.pop()
        if to_come:
            to_come[-1] -= 1
        if id(element) in wanted:
            holding.add(id(element))
            holding.update(map(id, around))
            left -= 1
            if not left:
                break
        if len(element):
            around.append(element)
            to_come.append(len(element))
    return holding


def not_read_rows(root: ET.Element, interfaces: ET.Element) -> list[str]:
    """The rows of what the document *root* states that no reader of
    the parser takes, given the ``<interfaces>`` element it reads.

    Above *interfaces*, and above the ``snmp-server`` and ``timezone``
    containers the SNMP and time-zone readers take, each element is a
    row of its own unless one of them is in it, and then its children
    are walked; so is a native element, so that each of its children
    (the host name, the routing, the users) is a row.  Below *interfaces*, each child a reader
    does not take is a row (:data:`_TAKES`).  One row a path however
    often it comes; past ``LEFT_OUT_ROWS_SHOWN`` one row counts the
    rest.

    No rows where the parser read neither an OpenConfig interface nor a
    native element: such a document is not one the parser knows, and a
    row would take from the job the sentence that says the input was not
    recognised (``_input_not_recognized`` in the pipeline).
    """
    first_native = next(
        (element for element in ticked(root.iter()) if _local(element.tag) == "native"),
        None,
    )
    if first_native is None and not any(
        child.tag == f"{{{_NS_IF}}}interface" for child in interfaces
    ):
        return []
    snmp = None
    if first_native is not None:
        snmp = next(
            (child for child in first_native if _local(child.tag) == "snmp-server"),
            None,
        )
    # What a reader takes: the interfaces, the SNMP block and the time
    # zone, no more.  ``summer-time`` beside the zone is a row.
    read = [
        interfaces,
        *(e for e in (snmp, timezone_of(root)) if e is not None),
    ]
    labels: dict[str, None] = {}
    _above(root, interfaces, read, _holding(root, read), labels)
    return unread_element_rows(labels)


def _above(
    root: ET.Element,
    interfaces: ET.Element,
    read: list[ET.Element],
    holds_a_read: set[int],
    labels: dict[str, None],
) -> None:
    """Put into *labels* the rows of what the document *root* holds,
    above what is read, that no reader takes, in document order.

    A walk with a stack of its own, not a call for each level: a
    document is nested as deep as its text says.  Past
    :data:`_DEEPEST` an element is a row whatever it holds.
    """
    root_path = [_local(root.tag)]
    if root is interfaces:
        _walk(root, "interfaces", root_path, labels)
        return
    if any(root is taken for taken in read):
        return
    stack = [(root, root_path, iter(list(root)))]
    while stack:
        tick()
        element, path, children = stack[-1]
        child = next(children, None)
        if child is None:
            stack.pop()
            continue
        local = _local(child.tag)
        if not local or local == "state":
            continue
        child_path = [*path, local]
        if (id(child) in holds_a_read or local == "native") and len(child_path) < _DEEPEST:
            if child is interfaces:
                _walk(child, "interfaces", child_path, labels)
            elif not any(child is taken for taken in read):
                stack.append((child, child_path, iter(list(child))))
            continue
        if _local(element.tag) == "native" and local == "version":
            # The format the configuration is written in, not configuration.
            continue
        labels[_row(child_path, child)] = None
