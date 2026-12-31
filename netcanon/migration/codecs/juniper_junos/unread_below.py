"""
What a Junos statement under a path the parser reads says that no
reader takes.

``parse._READ`` holds the paths a reader takes, with everything under
them: ``interfaces``, ``system login user``, ``routing-options static
route``.  A reader of such a path takes some of its statements, and
the others were in no output and in no row: a port's ``speed``, a
unit's ``rpf-check``, a syslog host's ``port``.  :data:`_BELOW` goes on
from there, a word at a time, down to what each reader takes, and the
first word it does not hold is what the row names
(:func:`what_is_not_read_below`).  So a statement nobody thought of is
said as well: the table lists what is read, never what is not.

A name, a number or an address an operator chose is known by its
PLACE in the grammar, not by its shape, and stands in a row as a
placeholder: a user called ``class`` is ``<name>``.

A line that states several things is named by the first word no reader
takes, and what it states after that has no row of its own.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

#: A word a row may show: a word of Junos's own, lower case with
#: digits and hyphens, beginning with a letter.  An address, a quoted
#: string or a name in capitals is not shown.
A_KEYWORD_RE = re.compile(r"[a-z][a-z0-9-]{0,63}")

#: What stands in a row for a word an operator chose; in the table,
#: the place of such a word.
_NAME, _UNIT, _ADDRESS, _VALUE = "<name>", "<N>", "<address>", "<value>"
_PLACES = (_NAME, _UNIT, _ADDRESS, _VALUE)

#: Read whole from here on, or in a row of another kind.
_ALL: Any = None
#: Not read, where any other word at the place is :data:`_ALL`.
_UNREAD: Any = False

#: At a level above the statements a reader of this table takes: any
#: other word there is ``parse._READ``'s to judge, and was.
_OTHER = ""
_ABOVE: dict[str, Any] = {_OTHER: _ALL}

#: At a level that says something with nothing under it: a family with
#: no address turns the protocol on, which the tree does not hold.
_BARE = ";"
_BARE_IS_SAID: dict[str, Any] = {_BARE: _UNREAD}

#: The end of a statement: a word after it is no word of Junos's, and
#: a row does not show it, whatever its shape.
_END: dict[str, Any] = {}
#: A statement that may hold others, of which no reader takes any: a
#: word after it is a keyword's place, like one at any level with words
#: of its own.
_NONE_READ: dict[str, Any] = {_OTHER: _UNREAD}
#: One value, and nothing after it.
_ONE: dict[str, Any] = {_VALUE: _END}

_CLIENT = {"dhcp": _ALL, "dhcp-client": _ALL}
_CLIENT_6 = {"dhcpv6-client": _ALL}

_INET = {
    **_BARE_IS_SAID,
    "address": {_ADDRESS: {
        "primary": _END, "virtual-gateway-address": _ONE, "vrrp-group": _ALL,
    }},
    "mtu": _ALL, **_CLIENT,
}
_INET6 = {
    **_BARE_IS_SAID,
    "address": {_ADDRESS: {
        "eui-64": _END, "virtual-gateway-address": _ONE, "vrrp-inet6-group": _ALL,
    }},
    "mtu": _ALL, **_CLIENT_6,
}
#: The families of a unit.  One that is not here makes the unit one
#: the tree does not hold, which has its own row
#: (``parse._a_unit_the_tree_holds``); ``iso`` and ``mpls`` do not.
_FAMILIES = {"inet": _INET, "inet6": _INET6, "iso": _UNREAD, "mpls": _UNREAD, _NAME: _ALL}
_SWITCHING = {
    **_BARE_IS_SAID,
    "interface-mode": _ALL, "port-mode": _ALL, "native-vlan-id": _ALL,
    "vlan": {"members": _ALL},
}
_A_UNIT = {
    "family": _FAMILIES,
    "description": _ALL, "disable": _ALL, "tunnel": _ALL, "encapsulation": _ALL,
    "vlan-id": _ALL, "vlan-tags": _ALL, "vlan-id-range": _ALL, "vlan-id-list": _ALL,
    "virtual-gateway-v4-mac": _ALL, "virtual-gateway-v6-mac": _ALL,
}
_UNIT_0 = {**_A_UNIT, "family": {**_FAMILIES, "ethernet-switching": _SWITCHING}}

#: A port's place in a bundle, and a reth's child link, which has a row.
_MEMBER = {"802.3ad": _ALL, "redundant-parent": _ALL}
_CONTAINERS = {
    "ether-options": _MEMBER, "gigether-options": _MEMBER, "fastether-options": _MEMBER,
}
_AN_INTERFACE = {
    "unit": {"0": _UNIT_0, _UNIT: _A_UNIT},
    "disable": _ALL, "description": _ALL, "mtu": _ALL, "native-vlan-id": _ALL,
    "encapsulation": _ALL,
    "vlan-tagging": _ALL, "stacked-vlan-tagging": _ALL, "flexible-vlan-tagging": _ALL,
    "aggregated-ether-options": {"lacp": {"active": _END, "passive": _END}},
    "redundant-ether-options": _ALL,
    **_CONTAINERS,
    # ``interfaces ge-0/0/0.0 family inet dhcp``.
    "family": {"inet": _CLIENT, "inet6": _CLIENT_6},
}
_IRB = {
    **_AN_INTERFACE,
    "unit": {"0": {**_UNIT_0, "mac": _ALL}, _UNIT: {**_A_UNIT, "mac": _ALL}},
}
_A_RANGE = {
    "member": _ALL, "member-range": _ALL,
    "description": _ALL, "mtu": _ALL, "disable": _ALL, "native-vlan-id": _ALL, **_CONTAINERS,
    "unit": {"0": {"family": {
        "ethernet-switching": _SWITCHING,
        "inet": {**_BARE_IS_SAID, "address": {_ADDRESS: _NONE_READ}, **_CLIENT},
        "inet6": {**_BARE_IS_SAID, "address": {_ADDRESS: {"eui-64": _END}}, **_CLIENT_6},
    }}, _UNIT: _UNREAD},
}

_A_ROUTE = {
    "next-hop": {_ADDRESS: _END},
    # A metric decides whether the next hop is one the tree holds, and
    # has a row of its own where it is not.
    "qualified-next-hop": {_ADDRESS: {"preference": _ONE, "metric": _ONE}},
    "preference": _ONE, "discard": _END,
    # In a row of their own.
    "next-table": _ALL, "reject": _ALL, "receive": _ALL,
    "lsp-next-hop": _ALL, "static-lsp-next-hop": _ALL,
    "p2mp-lsp-next-hop": _ALL, "spring-te-lsp-next-hop": _ALL,
}
_STATIC = {"route": {_ADDRESS: _A_ROUTE}, "defaults": {"preference": _ONE}}
_ROUTING_OPTIONS = {"static": _STATIC, "rib": {_NAME: {"static": _STATIC}}}

_IN_AN_INSTANCE = {"routing-instance": {_NAME: _END}}

#: What each reader takes, a word at a time from the top: a word and
#: what may follow it, or a place (:data:`_PLACES`) for a word an
#: operator chose.  A path that is not here is ``parse._READ``'s alone:
#: nothing is said of what is under it.
_BELOW: dict[str, Any] = {
    **_ABOVE,
    "interfaces": {
        "interface-range": {_NAME: _A_RANGE}, "irb": _IRB, _NAME: _AN_INTERFACE,
    },
    "routing-options": _ROUTING_OPTIONS,
    "routing-instances": {_NAME: {**_ABOVE, "routing-options": _ROUTING_OPTIONS}},
    "system": {
        **_ABOVE,
        "name-server": {_ADDRESS: _IN_AN_INSTANCE},
        "ntp": {"server": {_ADDRESS: _IN_AN_INSTANCE}},
        # ``any any`` is every message, which is what a server in the
        # tree is sent, and what is written for one.
        "syslog": {**_ABOVE, "host": {_ADDRESS: {**_IN_AN_INSTANCE, "any": {"any": _END}}}},
        "login": {"user": {_NAME: {
            "class": _ALL, "authentication": {"encrypted-password": _ALL},
            # Not read, and not said, by decision: the number of the
            # account's record on this device, for which every device
            # has its own.  The one entry here that is not held.
            "uid": _ALL,
        }}},
        "services": {
            "dhcp-local-server": {"group": {_NAME: {"interface": {_NAME: _NONE_READ}}}},
            "dhcp": {"pool": {_ADDRESS: {
                "address-range": _ALL, "exclude-address": _ALL, "router": _ALL,
                "name-server": _ALL, "maximum-lease-time": _ALL, "domain-name": _ALL,
            }}},
        },
    },
    # A group's name is its traps' community.  Where its traps go
    # otherwise than the tree says has a row of its own.
    "snmp": {**_ABOVE, "trap-group": {_NAME: {
        "targets": _ALL, "destination-port": _ALL, "routing-instance": _ALL,
        "logical-system": _ALL,
    }}},
    "access": {"address-assignment": {"pool": {_NAME: {"family": {"inet": {
        "network": _ALL, "range": _ALL, "excluded-address": _ALL, "excluded-range": _ALL,
        "dhcp-attributes": {
            "router": _ALL, "name-server": _ALL, "maximum-lease-time": _ALL,
            "domain-name": _ALL,
        },
    }}}}}},
}

#: A word that is in the table for what it opens, and is still a
#: device's name or a unit's number: how a row shows it.
_SHOWN_AS = {"irb": _NAME, "0": _UNIT}


def what_is_not_read_below(tokens: Sequence[str]) -> tuple[str, ...] | None:
    """What a row names of the statement *tokens*, one under a path a
    reader takes: its path down to the first word no reader takes, a
    word an operator chose standing as a placeholder.  ``None`` where
    the statement is read, or its row is of another kind.

    A word is shown only where a word of Junos's goes and only in the
    shape of one.  Any other is ``<value>``: one after the end of a
    statement (:data:`_END`), whatever its shape, and one of another
    shape where a keyword goes.
    """
    level: Any = _BELOW
    shown: list[str] = []
    for word in tokens:
        place = next((p for p in _PLACES if p in level), None)
        below = level.get(word, level[place] if place else level.get(_OTHER, _UNREAD))
        if below is _UNREAD:
            if word in level or not place:
                last = word if level and A_KEYWORD_RE.fullmatch(word) else _VALUE
            else:
                last = place
            return (*shown, last)
        shown.append(_SHOWN_AS.get(word, word) if word in level else place or word)
        if below is _ALL:
            return None
        level = below
    return tuple(shown) if _BARE in level else None
