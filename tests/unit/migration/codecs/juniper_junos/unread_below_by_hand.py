"""What the Junos readers take of a statement under a path they read,
typed by hand for the tests: each statement a reader takes, as an
example that moves the tree, and the reading of a statement against
them.  Not taken from ``unread_below``, whose table the tests hold to
this one."""

from __future__ import annotations

import re

#: A word an operator chose, by its place; how a row shows it.
_PLACES = ("<name>", "<N>", "<address>", "<value>")
#: What a unit says that a reader takes, and an example of each.  ``...``
#: at the end is anything after it.
_FAMILY_INET = {
    "address <address>": "address 192.0.2.77/24",
    "address <address> primary": "address 192.0.2.77/24 primary",
    "address <address> virtual-gateway-address <value>":
        "address 192.0.2.77/24 virtual-gateway-address 192.0.2.1",
    "address <address> vrrp-group ...": "address 192.0.2.77/24 vrrp-group 1 virtual-address 192.0.2.1",
    "mtu ...": "mtu 1400",
    "dhcp ...": "dhcp",
    "dhcp-client ...": "dhcp-client",
}
_FAMILY_INET6 = {
    "address <address>": "address 2001:db8::77/64",
    "address <address> eui-64": "address 2001:db8:77::/64 eui-64",
    "address <address> virtual-gateway-address <value>":
        "address 2001:db8::77/64 virtual-gateway-address 2001:db8::1",
    "address <address> vrrp-inet6-group ...":
        "address 2001:db8::77/64 vrrp-inet6-group 1 virtual-inet6-address 2001:db8::1",
    "mtu ...": "mtu 1400",
    "dhcpv6-client ...": "dhcpv6-client client-type stateful",
}
_SWITCHING = {
    "interface-mode ...": "interface-mode trunk",
    "port-mode ...": "port-mode trunk",
    "native-vlan-id ...": "native-vlan-id 7",
    "vlan members ...": "vlan members 10",
}
_UNIT = {
    "description ...": "description fakeText",
    "disable ...": "disable",
    "tunnel ...": "tunnel source 192.0.2.1",
    "encapsulation ...": "encapsulation vlan-bridge",
    "vlan-id ...": "vlan-id 10",
    "vlan-tags ...": "vlan-tags outer 10 inner 20",
    "vlan-id-range ...": "vlan-id-range 10-20",
    "vlan-id-list ...": "vlan-id-list 10-20",
    "virtual-gateway-v4-mac ...": "virtual-gateway-v4-mac 02:00:00:00:00:05",
    "virtual-gateway-v6-mac ...": "virtual-gateway-v6-mac 02:00:00:00:00:06",
    # A unit of another family is one the tree does not hold, and is in
    # a row of its own.
    "family <name> ...": "family ccc",
    **{f"family inet {k}": f"family inet {v}" for k, v in _FAMILY_INET.items()},
    **{f"family inet6 {k}": f"family inet6 {v}" for k, v in _FAMILY_INET6.items()},
}
_UNIT_0 = {
    **_UNIT, **{f"family ethernet-switching {k}": f"family ethernet-switching {v}" for k, v in _SWITCHING.items()},
}
_BUNDLED = {
    f"{kind} {what}": f"{kind} {example}"
    for kind in ("ether-options", "gigether-options", "fastether-options")
    for what, example in (("802.3ad ...", "802.3ad ae7"), ("redundant-parent ...", "redundant-parent reth0"))
}
_INTERFACE = {
    "disable ...": "disable",
    "description ...": "description fakeText",
    "mtu ...": "mtu 9000",
    "native-vlan-id ...": "native-vlan-id 7",
    "encapsulation ...": "encapsulation ethernet-ccc",
    "vlan-tagging ...": "vlan-tagging",
    "stacked-vlan-tagging ...": "stacked-vlan-tagging",
    "flexible-vlan-tagging ...": "flexible-vlan-tagging",
    "aggregated-ether-options lacp active": "aggregated-ether-options lacp active",
    "aggregated-ether-options lacp passive": "aggregated-ether-options lacp passive",
    "redundant-ether-options ...": "redundant-ether-options redundancy-group 1",
    **_BUNDLED,
    "family inet dhcp ...": "family inet dhcp",
    "family inet dhcp-client ...": "family inet dhcp-client",
    "family inet6 dhcpv6-client ...": "family inet6 dhcpv6-client client-type stateful",
}
_RANGE = {
    "member ...": "member ge-0/0/8",
    "member-range ...": "member-range ge-0/0/8 to ge-0/0/8",
    "description ...": "description fakeText",
    "mtu ...": "mtu 9000",
    "disable ...": "disable",
    "native-vlan-id ...": "native-vlan-id 10",
    **_BUNDLED,
    **{f"unit 0 family ethernet-switching {k}": f"unit 0 family ethernet-switching {v}" for k, v in _SWITCHING.items()},
    "unit 0 family inet address <address>": "unit 0 family inet address 192.0.2.77/24",
    "unit 0 family inet dhcp ...": "unit 0 family inet dhcp",
    "unit 0 family inet dhcp-client ...": "unit 0 family inet dhcp-client",
    "unit 0 family inet6 address <address>": "unit 0 family inet6 address 2001:db8::77/64",
    "unit 0 family inet6 address <address> eui-64": "unit 0 family inet6 address 2001:db8:77::/64 eui-64",
    "unit 0 family inet6 dhcpv6-client ...": "unit 0 family inet6 dhcpv6-client client-type stateful",
}
_ROUTE = {
    f"static {what}": f"static {example}"
    for what, example in (
        ("route <address> next-hop <address>", "route 198.51.100.0/24 next-hop 192.0.2.8"),
        ("route <address> qualified-next-hop <address>", "route 198.51.100.0/24 qualified-next-hop 192.0.2.8"),
        ("route <address> qualified-next-hop <address> preference <value>",
         "route 198.51.100.0/24 qualified-next-hop 192.0.2.8 preference 200"),
        ("route <address> qualified-next-hop <address> metric <value>",
         "route 198.51.100.0/24 qualified-next-hop 192.0.2.8 metric 5"),
        ("route <address> preference <value>", "route 198.51.100.0/24 preference 9"),
        ("route <address> discard", "route 198.51.100.0/24 discard"),
        ("route <address> next-table ...", "route 198.51.100.0/24 next-table fakeVrf.inet.0"),
        ("route <address> lsp-next-hop ...", "route 198.51.100.0/24 lsp-next-hop fakePath"),
        ("route <address> static-lsp-next-hop ...", "route 198.51.100.0/24 static-lsp-next-hop fakePath"),
        ("route <address> p2mp-lsp-next-hop ...", "route 198.51.100.0/24 p2mp-lsp-next-hop fakePath"),
        ("route <address> spring-te-lsp-next-hop ...", "route 198.51.100.0/24 spring-te-lsp-next-hop fakePath"),
        ("route <address> reject ...", "route 198.51.100.0/24 reject"),
        ("route <address> receive ...", "route 198.51.100.0/24 receive"),
        ("defaults preference <value>", "defaults preference 7"),
    )
}

#: The paths this module judges a statement under, and what is read
#: under each: the most particular first, for a word that is a place's
#: own in one path and a word of Junos's in another.
READ_BELOW: dict[str, dict[str, str]] = {
    "interfaces interface-range <name>": _RANGE,
    **{
        f"interfaces {port}": {
            **_INTERFACE,
            **{f"unit 0 {k}": f"unit 0 {v}" for k, v in (_UNIT_0 | mac).items()},
            **{f"unit <N> {k}": f"unit 10 {v}" for k, v in (_UNIT | mac).items()},
        }
        for port, mac in (("irb", {"mac ...": "mac 02:00:00:00:00:07"}), ("<name>", {}))
    },
    "routing-options": {
        **_ROUTE, **{f"rib <name> {k}": f"rib inet.0 {v}" for k, v in _ROUTE.items()},
    },
    "routing-instances <name> routing-options": {
        **_ROUTE, **{f"rib <name> {k}": f"rib fakeVrf.inet.0 {v}" for k, v in _ROUTE.items()},
    },
    "system name-server <address>": {"routing-instance <name>": "routing-instance mgmt_junos"},
    "system ntp server <address>": {"routing-instance <name>": "routing-instance mgmt_junos"},
    "system syslog host <address>": {
        "routing-instance <name>": "routing-instance mgmt_junos", "any any": "any any",
    },
    "system login user <name>": {
        "class ...": "class operator",
        "authentication encrypted-password ...": 'authentication encrypted-password "$6$fake$hash"',
        "uid ...": "uid 2001",
    },
    "system services dhcp-local-server": {
        "group <name> interface <name>": "group fakeDhcp interface ge-0/0/0.0",
    },
    "system services dhcp": {f"pool <address> {k}": f"pool 203.0.113.0/24 {v}" for k, v in {
        "address-range ...": "address-range low 203.0.113.10 high 203.0.113.20",
        "exclude-address ...": "exclude-address 203.0.113.55",
        "router ...": "router 203.0.113.1",
        "name-server ...": "name-server 203.0.113.2",
        "maximum-lease-time ...": "maximum-lease-time 3600",
        "domain-name ...": "domain-name example.org",
    }.items()},
    "access address-assignment pool <name>": {f"family inet {k}": f"family inet {v}" for k, v in {
        "network ...": "network 192.0.2.0/25",
        "range ...": "range R2 low 192.0.2.30",
        "excluded-address ...": "excluded-address 192.0.2.15",
        "excluded-range ...": "excluded-range E low 192.0.2.12",
        "dhcp-attributes router ...": "dhcp-attributes router 192.0.2.1",
        "dhcp-attributes name-server ...": "dhcp-attributes name-server 192.0.2.3",
        "dhcp-attributes maximum-lease-time ...": "dhcp-attributes maximum-lease-time 3600",
        "dhcp-attributes domain-name ...": "dhcp-attributes domain-name example.org",
    }.items()},
    "snmp trap-group <name>": {
        "targets ...": "targets 192.0.2.10",
        "destination-port ...": "destination-port 5162",
        "routing-instance ...": "routing-instance mgmt_junos",
        "logical-system ...": "logical-system fakeSystem",
    },
}
#: The statement each of these paths is under, where it is not the path
#: with its places filled in as :func:`example_of` fills them.
_FILLED = {"<name>": "fakeVrf", "<address>": "192.0.2.5", "<N>": "10"}
_FILLED_FOR = {
    "interfaces <name>": "interfaces ge-0/0/0",
    "interfaces interface-range <name>": "interfaces interface-range fakeRange",
    "system login user <name>": "system login user fakeUser",
    "access address-assignment pool <name>": "access address-assignment pool fakePool",
    "snmp trap-group <name>": "snmp trap-group fakeTraps",
}

#: A family that states nothing: the protocol is on and has no address,
#: and the tree does not hold that.
_BARE = re.compile(
    r"interfaces (?:interface-range )?\S+ unit \S+ family (?:inet|inet6|ethernet-switching)\Z",
)
#: A family no reader takes, and which gives a unit no row of its own.
_NO_READER = (("family", "iso"), ("family", "mpls"))
#: Statements that are whole and may hold others, none of them read.
#: After any other whole statement with no more to read, a word is no
#: keyword and is not shown.
_MAY_HOLD_MORE = re.compile(
    r"interfaces interface-range <name> unit <N> family inet6? address <address>\Z"
    r"|system services dhcp-local-server group <name> interface <name>\Z",
)
_KEYWORD = re.compile(r"[a-z][a-z0-9-]{0,63}\Z")


def line_of(path: str) -> str:
    """The ``set`` line of *path*, its places filled in."""
    return "set " + (_FILLED_FOR.get(path) or " ".join(_FILLED.get(word, word) for word in path.split()))


def example_of(path: str, what: str) -> str:
    """The ``set`` line of the example typed for *what* under *path*."""
    return f"{line_of(path)} {READ_BELOW[path][what]}"


def _matches(path: list[str], words: list[str]) -> bool:
    return len(words) >= len(path) and all(p in _PLACES or p == w for p, w in zip(path, words))


def path_below(words: list[str]) -> tuple[tuple[str, ...], int] | None:
    """What a row names of a statement of *words* under a path that is
    read, and how many of its words are read; ``None`` where all are, or
    no path of :data:`READ_BELOW` is above it."""
    path = next((p for p in READ_BELOW if _matches(p.split(), words)), None)
    if path is None:
        return None
    shown = path.replace("interfaces irb", "interfaces <name>").split()
    at = len(shown)
    rules = [what.split() for what in READ_BELOW[path]]
    while at < len(words):
        rules = [rule for rule in rules if rule]
        exact = [rule[1:] for rule in rules if rule[0] == words[at]]
        place = next((rule[0] for rule in rules if rule[0] in _PLACES), None)
        if not exact and (place is None or (shown[-1], words[at]) in _NO_READER):
            keyword = (rules or _MAY_HOLD_MORE.match(" ".join(shown))) and _KEYWORD.match(words[at])
            last = "<N>" if shown[-1] == "unit" else words[at] if keyword else "<value>"
            return (*shown, last), at
        if exact:
            shown.append("<N>" if shown[-1] == "unit" else words[at])
            rules = exact
        else:
            shown.append(str(place))
            rules = [rule[1:] for rule in rules if rule[0] == place]
        at += 1
        if ["..."] in rules:
            return None
    said = " ".join(words)
    bare = _BARE.match(said) and (words[-1] != "ethernet-switching" or words[words.index("unit") + 1] == "0")
    return (tuple(shown), at) if bare else None
