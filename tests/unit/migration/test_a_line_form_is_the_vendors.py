"""Each line form an output has is one the platform is known to print or take.

Every other check of an output reads it with the target's own parser, or
with a reader written from the same idea of the grammar.  A renderer that
writes a line the platform does not have, and a parser that reads the
line back, agree with each other.  An IPv6 VRRP address of FortiOS stood
in the block for IPv4, an ``mtu`` line on an AOS-CX VLAN interface, a
description in a Junos VRRP group, IOS-XE's words for an IPv6 address by
SLAAC on EOS, an SNMP view of OS10 by a name where Dell has a number.
Each was found by reading what the vendor says, and not by a test.

This module asks after the FORM of every line.  The probes of
``test_a_supported_path_is_written`` build a small tree for each path of
the canonical model, and :func:`_more` two no probe builds; each public
codec renders each of them, as a port and as a VLAN interface, from a
config of its own platform and from another's.  A reader of this
module's own takes a line with the block it is in (``interface <v> >
vrrp <v> ipv4 <v>``), the values taken out, and the form has to be one
of four:

* a line of a committed config of the platform, in the same block: a
  config a device printed, or one its owner wrote for it (never one this
  project wrote, which has the forms the project thought right);
* a form of :data:`DOCUMENTED`, with the vendor's page that has it;
* a form of :data:`NOT_ESTABLISHED`, with what was looked for;
* a form of :data:`OURS_ALONE`, which stands in the config this project
  wrote for the platform and nowhere else, and which nobody has looked
  up: what was left when the module was written.

The tables are typed by hand and compared with what is measured for
equality: a form that is in none of them fails, and so does an entry
whose form is no longer written, or now stands in a committed config.

**What the tables are worth.**  The pages were found, and are quoted, by
web searches of the vendors' own documentation (December 2026); none was
opened, except where an entry's key says its pages were read.  A page
that has the statement says the platform takes it; it
does not say on which release or model, or that the line does what the
source's did, and the search did not always show the block a page has it
in.  A form of :data:`NOT_ESTABLISHED` or :data:`OURS_ALONE` is not known
to be wrong.

**What it does not reach.**  A value (``9216`` where the platform's
largest is 9198); a line that is right alone and not beside another; a
sub-interface's line on a port, and a LAG's, which are one ``<v>`` here;
a form only a tree nobody built has; and the NETCONF codec of IOS-XE,
whose output is a document of Cisco's YANG model and no line of a config
(:data:`NOT_ASKED`).
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from functools import cache

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalVRRPGroup,
)
from netcanon.migration.canonical.port_names import translate_port_names
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from tests.unit.migration.test_a_supported_path_is_written import PROBES, _At
from tests.unit.migration.test_vlan_members_reach_the_output import CAPTURES

#: A line with the lines of the blocks it is in, outermost first.
Line = tuple[str, ...]

#: The public codecs this module does not ask, and why.
NOT_ASKED = {
    "cisco_iosxe": "a NETCONF document of Cisco's YANG model, not lines of a config",
}
TARGETS = sorted(set(list_public_codecs()) - set(NOT_ASKED))


# ---------------------------------------------------------------------------
# The readers: a text as its lines, each with the blocks it is in
# ---------------------------------------------------------------------------


def _indented(text: str) -> Iterator[Line]:
    """A config whose blocks are indented (the CLIs of Cisco, Arista,
    HPE and Dell).  A bare ``exit`` ends a block and is no statement."""
    stack: list[tuple[int, str]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line == "exit" or line.startswith(("!", "#", ";")):
            continue
        depth = len(raw) - len(raw.lstrip())
        while stack and stack[-1][0] >= depth:
            stack.pop()
        yield (*(header for _, header in stack), line)
        stack.append((depth, line))


def _fortios(text: str) -> Iterator[Line]:
    """FortiOS: ``config`` and ``edit`` open a block, ``end`` and
    ``next`` close it."""
    stack: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line in ("next", "end"):
            if stack:
                stack.pop()
        elif line.startswith("config "):
            stack.append(line)
            yield tuple(stack)
        elif line.startswith("edit "):
            yield (*stack, line)
            stack.append("edit")
        else:
            yield (*stack, line)


def _set_lines(text: str) -> Iterator[Line]:
    """The set form of Junos and VyOS: a line says its own path."""
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("set "):
            yield (line,)


def _vyos(text: str) -> Iterator[Line]:
    """VyOS: the set form, or the braces of ``config.boot``."""
    if re.search(r"^set ", text, re.M):
        yield from _set_lines(text)
        return
    stack: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("/*", "//", "#")):
            continue
        if line == "}":
            if stack:
                stack.pop()
        elif line.endswith("{"):
            stack.append(line[:-1].strip())
            yield (" ".join(["set", *stack]),)
        else:
            yield (" ".join(["set", *stack, line]),)


def _routeros(text: str) -> Iterator[Line]:
    """RouterOS: each property of a line, under its menu and verb."""
    menu = ""
    for raw in re.sub(r"\\\r?\n\s*", "", text).splitlines():
        line = raw.strip()
        m = re.match(r"(/[a-z0-9 /-]+?)(?:\s+((?:add|set)\b.*))?$", line)
        if m:
            menu = m.group(1).strip("/ ").replace("/", " ")
            line = m.group(2) or ""
        if not line or line.startswith("#"):
            continue
        verb = line.split()[0]
        bare = re.sub(r'"[^"]*"|\[[^]]*\]', "", line)
        for name in re.findall(r"(?:^|\s)([a-z][a-z0-9.-]*)=", bare):
            yield (menu, verb, f"{name}=")


#: The elements of OPNsense whose children are named after a zone.
_ZONES = frozenset({"interfaces", "dhcpd"})


def _elements(text: str) -> Iterator[Line]:
    """OPNsense: each element of ``config.xml`` with those it is in, a
    zone's element (``<lan>``, ``<opt1>``) by one name for them all.
    One committed config is a terminal's, with the command that printed
    it in front."""

    def walk(element: ET.Element, path: Line) -> Iterator[Line]:
        if isinstance(element.tag, str):
            zone = len(path) == 2 and path[1] in _ZONES
            path = (*path, "zone0" if zone else element.tag)
            yield path
            for child in element:
                yield from walk(child, path)

    yield from walk(ET.fromstring(text[max(text.find("<?xml"), 0):text.rindex(">") + 1]), ())


READERS: dict[str, Callable[[str], Iterator[Line]]] = {
    **dict.fromkeys(TARGETS, _indented),
    "fortigate_cli": _fortios,
    "juniper_junos": _set_lines,
    "mikrotik_routeros": _routeros,
    "opnsense": _elements,
    "vyos": _vyos,
}


# ---------------------------------------------------------------------------
# A line's form: its keywords, with the values taken out
# ---------------------------------------------------------------------------

#: The words of a grammar that hold a digit and are no value.
KEYWORDS_WITH_A_DIGIT = frozenset({
    "2c", "aes-128", "aes-256", "aes128", "aes256", "authentication-md5", "dhcpv6", "dhcpv6-client",
    "dot1Q", "dot1q", "duid-type", "family-inet6", "host-key-v2", "inet6",
    "inet6-advertise-interval", "ip6-address", "ip6-allowaccess", "ip6-extra-addr", "ip6-mode",
    "ipaddrv6", "ipv4", "ipv6", "l2vpn", "l3-interface", "l3vni", "md5", "privacy-aes128",
    "second-dot1q", "sha1", "sha256", "snmpv3", "subnetv6", "v1", "v2c", "v3", "v3-protocol=",
    "ver1", "ver2c", "ver3", "virtual-inet6-address", "vrip6", "vrrp-inet6-group", "vrrp6",
    "vrrpv3",
})

#: The words after which a config has a name somebody chose.
NAMED_BY = frozenset({
    "class", "group", "notify-view", "read", "read-view", "role", "view", "write", "write-view",
})

#: Values that are words: the host name and VRF of the probes, a time zone.
NAMES = frozenset({"h", "VRFZ", "UTC", "utc"})

#: An interface that is no port keeps its kind in the form: a line of a
#: port does not vouch for the same line of a VLAN interface.
_KIND = re.compile(r"(vlan|loopback|tunnel|nve|vxlan|irb\.|tun)\d[\d.]*", re.I)

VALUE = "<v>"

#: An address with its prefix length.  Which of the two a line takes is
#: part of its form: ``ipv6 address <v> link-local`` is IOS-XE's.
PREFIX = "<p>"
_PREFIX = re.compile(r"(?:(?:\d+\.){3}\d+|[0-9a-f:]*:[0-9a-f:.]*)/\d+", re.I)


def _words(line: str) -> list[str]:
    return re.findall(r'"[^"]*"|\'[^\']*\'|\S+', line)


@cache
def _shape(word: str) -> str:
    """*word* with its value taken out: a keyword as it stands."""
    if word in KEYWORDS_WITH_A_DIGIT or VALUE in word:
        return word
    if _PREFIX.fullmatch(word):
        return PREFIX
    if kind := _KIND.fullmatch(word):
        return kind.group(1).lower() + VALUE
    if word in NAMES or word.startswith(('"', "'", "zz")) or re.search(r"[\d:/]", word):
        return VALUE
    return word


def form(line: Line) -> str:
    """*line* with its values taken out, its blocks before it."""
    parts = []
    for part in line:
        words = _words(part)
        parts.append(" ".join(
            VALUE if before in NAMED_BY else _shape(word)
            for before, word in zip(["", *words], words, strict=False)
        ))
    return " > ".join(parts)


def _takes(want: str, have: str) -> bool:
    """Whether the word *want* of a form stands for the word *have* of a
    config: the same keyword, or a value and any word that is no
    interface of a kind of its own (``irb`` among them) and no prefix."""
    shape = _shape(have)
    return want == shape or (want == VALUE and VALUE not in shape and shape not in ("irb", PREFIX))


def _fits(line: Line, wanted: str) -> bool:
    """Whether *line*, of a committed config, has the form *wanted*."""
    parts = wanted.split(" > ")
    return len(parts) == len(line) and all(
        len(have) == len(want) and all(map(_takes, want, have))
        for have, want in ((_words(h), w.split()) for h, w in zip(line, parts, strict=True))
    )


@cache
def _printed(target: str, *, ours: bool = False) -> dict[tuple[int, ...], set[Line]]:
    """The lines of the platform's committed configs, by how many words
    each part has: those a device printed or its owner wrote, or *ours*."""
    lines: dict[tuple[int, ...], set[Line]] = {}
    for codec, label, path in CAPTURES:
        if codec == target and label.startswith("real/") != ours:
            for line in READERS[target](path.read_text(encoding="utf-8", errors="replace")):
                lines.setdefault(tuple(len(_words(part)) for part in line), set()).add(line)
    return lines


def stands(target: str, wanted: str, *, ours: bool = False) -> bool:
    """Whether a committed config of *target* has a line of the form."""
    shape = tuple(len(part.split()) for part in wanted.split(" > "))
    return any(_fits(line, wanted) for line in _printed(target, ours=ours).get(shape, ()))


# ---------------------------------------------------------------------------
# What each codec writes
# ---------------------------------------------------------------------------


def _more(target: str, shape: str) -> Iterator[CanonicalIntent]:
    """Trees no probe builds, each for a line a probe does not reach: a
    VRRP group with a link-local virtual address, which IOS-XE needs to
    write one, an address by router advertisement, for NX-OS a group of
    IPv6 addresses that states version 3, which it writes in a
    ``vrrpv3`` group of IPv6 addresses (the statements of the CLI
    example of Cisco's NX-API REST guide, 10.6(x)), and for Junos a
    group of version 3 with an interval, which it writes as
    ``fast-interval`` (Juniper's "Configuring VRRP")."""
    svi = shape == "svi"
    here = {
        "name": "Vlan10" if svi else "Ethernet1",
        "interface_type": "ianaift:l3ipvlan" if svi else "ianaift:ethernetCsmacd",
        "enabled": True,
    }
    yield CanonicalIntent(hostname="zzhost", interfaces=[CanonicalInterface(
        **here,
        ipv4_addresses=[CanonicalIPv4Address(ip="10.7.7.1", prefix_length=24)],
        ipv6_addresses=[CanonicalIPv6Address(ip="2001:db8:7::1", prefix_length=64)],
        vrrp_groups=[CanonicalVRRPGroup(
            group_id=7, mode="vrrp", virtual_ips=["10.7.7.254"],
            virtual_ipv6s=["fe80::7", "2001:db8:7::fe"], priority=120, preempt=False,
            advertisement_interval=3, description="zzvrrpdesc",
            track_interfaces=["Ethernet2"], track_decrements={"Ethernet2": 20},
        )],
    ), CanonicalInterface(name="Ethernet2", interface_type="ianaift:ethernetCsmacd")])
    yield CanonicalIntent(hostname="zzhost", interfaces=[
        CanonicalInterface(**here, dhcp_client_v6="slaac"),
    ])
    if target == "cisco_nxos":
        yield CanonicalIntent(hostname="zzhost", interfaces=[CanonicalInterface(
            **here,
            ipv6_addresses=[CanonicalIPv6Address(ip="2001:db8:7::1", prefix_length=64)],
            vrrp_groups=[CanonicalVRRPGroup(
                group_id=7, mode="vrrp", vrrp_version=3,
                virtual_ipv6s=["fe80::7", "2001:db8:7::fe"], priority=120, preempt=False,
            )],
        )])
    if target == "juniper_junos":
        yield CanonicalIntent(hostname="zzhost", interfaces=[CanonicalInterface(
            **here,
            ipv4_addresses=[CanonicalIPv4Address(ip="10.7.7.1", prefix_length=24)],
            vrrp_groups=[CanonicalVRRPGroup(
                group_id=7, mode="vrrp", vrrp_version=3, virtual_ips=["10.7.7.254"],
                advertisement_interval=3,
            )],
        )])


@cache
def _written(target: str) -> dict[str, Line]:
    """Each form *target* writes for one of the trees, with a line that
    has it.  An interface *target* has no name for is left out, as in a
    job: a line of it is no line of the platform's."""
    codec = get_codec(target)
    own = codec.capabilities.vendor_id
    forms: dict[str, Line] = {}
    for shape in ("port", "svi"):
        at = _At(target, shape)
        for source in (own, "cisco_iosxe" if own == "arista_eos" else "arista_eos"):
            for tree in [*(build(at) for build, _paths in PROBES.values()), *_more(target, shape)]:
                translate_port_names(tree, get_codec("arista_eos"), codec)
                tree.source_vendor = source
                for line in READERS[target](codec.render(tree)):
                    forms.setdefault(form(line), line)
    return forms


def unproved(target: str) -> set[str]:
    """The forms *target* writes that no committed config of it has."""
    return {wanted for wanted in _written(target) if not stands(target, wanted)}


# ---------------------------------------------------------------------------
# The forms no committed config has
# ---------------------------------------------------------------------------

#: target -> the vendor's page -> the forms the page has, one a line;
#: ``{a|b}`` stands for a line with each.
DOCUMENTED: dict[str, dict[str, str]] = {
    "arista_eos": {
        "EOS User Manual, VRRP and VARP (eos-vrrp-and-varp)": """
            interface {<v>|vlan<v>} > no vrrp <v> preempt
            interface {<v>|vlan<v>} > vrrp <v> advertisement interval <v>
            interface {<v>|vlan<v>} > vrrp <v> ipv4 <v> secondary
            interface {<v>|vlan<v>} > vrrp <v> {ipv4|ipv6|priority-level} <v>
            interface {<v>|vlan<v>} > vrrp <v> peer authentication text <v>
            interface {<v>|vlan<v>} > vrrp <v> session description <v>
            interface {<v>|vlan<v>} > vrrp <v> tracked-object <v> decrement <v>
            interface vlan<v> > {ip|ipv6} virtual-router address <v>
            track <v> interface <v> line-protocol
        """,
        "EOS User Manual 4.37.1F, VRRP and VARP, the version of a group's IPv4 addresses "
        "(vrrp <id> ipv4 version 2|3; IPv6 supports version 3 alone) (chapter read, December 2026)": """
            interface {<v>|vlan<v>} > vrrp <v> ipv4 version <v>
        """,
        "EOS User Manual, IPv4 (eos-ipv4)": """
            interface {<v>|vlan<v>} > ip address <p> secondary
            ip route <p> <v> <v>
            ip route <p> tunnel<v>
        """,
        "EOS User Manual, IPv6 (eos-ipv6)": """
            interface {<v>|vlan<v>} > ipv6 address auto-config
            interface vlan<v> > ipv6 address <p>
        """,
        "EOS User Manual, DHCP server (eos-configuring-dhcp)": """
            dhcp server
            dhcp server > dns domain name ipv4 <v>
            dhcp server > subnet <p>
            dhcp server > subnet <p> > default-gateway <v>
            dhcp server > subnet <p> > dns server <v>
            dhcp server > subnet <p> > range <v> <v>
            interface <v> > ipv6 address <p> link-local
        """,
        "EOS User Manual, Port channels and LACP (eos-port-channels-and-lacp)": """
            interface <v> > channel-group <v> mode on
        """,
        "EOS User Manual, VLANs (802.1Q tag of a routed subinterface)": """
            interface <v> > encapsulation dot1q vlan <v> inner <v>
        """,
        "EOS User Manual, GRE tunneling (eos-section-28-10-ipv4-gre-tunneling)": """
            interface tunnel<v>
            interface tunnel<v> > ip address <p>
            interface tunnel<v> > tunnel {destination|source} <v>
            interface tunnel<v> > tunnel mode gre
            interface tunnel<v> > tunnel source interface <v>
            interface tunnel<v> > tunnel source interface vlan<v>
        """,
        "EOS User Manual, User security (eos-user-security)": """
            radius-server host <v> key <v>
        """,
        "EOS User Manual, SNMP (eos-snmp)": """
            snmp-server group <v> v3 priv read <v> write <v>
            snmp-server host <v> informs version 2c <v>
            snmp-server host <v> version 2c <v>
            snmp-server host <v> version <v> priv <v>
            snmp-server user <v> <v> v3 auth sha <v> priv aes <v>
            snmp-server view <v> iso included
        """,
        "EOS User Manual, MTU of all layer 3 interfaces (eos-setting-the-mtu-for-all-layer-3-interfaces)": """
            interface vlan<v> > mtu <v>
        """,
    },
    "aruba_aoscx": {
        "AOS-CX 10.13 Fundamentals and command guides, 8400": """
            interface <v> > encapsulation dot1q <v>
            interface <v> > ipv6 address <p>
            interface {<v>|vlan <v>} > ip address <p> secondary
            ip dns domain-name <v>
            snmp-server system-location <v>
            user <v> group <v> password plaintext <v>
            vlan <v> > description <v>
        """,
        "AOS-CX 10.13 IP Routing Guide, ip route (ip_route_8400)": """
            ip route <p> <v> {distance|vrf} <v>
            ip route <p> nullroute distance <v>
        """,
        "AOS-CX 10.13 VXLAN Guide": """
            interface vxlan <v> > vni <v> > routing
            interface vxlan <v> > vni <v> > {vrf|vtep-peer} <v>
            vrf <v> > rd <v>
            vrf <v> > route-target {export|import} <v> evpn
        """,
        "AOS-CX 10.15 SNMP/MIB Guide, `snmp-server snmpv3-only` (one word)": """
            snmp-server <v>
        """,
        "AOS-CX 10.13 and 10.14 SNMP/MIB Guide": """
            snmp-server community <v>
            snmp-server community <v> > access-level rw
            snmp-server host <v> {inform|trap} version v2c community <v>
            snmp-server host <v> trap version v3 user <v>
            snmpv3 user <v> auth sha auth-pass ciphertext <v> priv aes priv-pass ciphertext <v>
            snmpv3 user <v> auth sha auth-pass ciphertext <v> priv aes priv-pass ciphertext <v> access-level rw
            snmpv3 user <v> auth sha auth-pass plaintext <v> priv aes priv-pass plaintext <v> access-level {ro|rw}
        """,
        "AOS-CX 10.14 IP Services Guide, ipv6 address link-local (ipv-add-lin-loc-10)": """
            interface {<v>|vlan <v>} > ipv6 address link-local <p>
            interface vlan <v> > ipv6 address link-local
        """,
        "AOS-CX 10.10 guide, ipv6 address autoconfig (search excerpts)": """
            interface {<v>|vlan <v>} > ipv6 address autoconfig
        """,
        "AOS-CX 10.13 ip dhcp, 10.15 and 10.16 IP Services Guides, ipv6 dhcp (search excerpts)": """
            interface vlan <v> > {ip|ipv6} dhcp
        """,
        "AOS-CX 10.13 Link Aggregation Guide": """
            interface lag <v> > ip address <p>
        """,
    },
    "aruba_aoss": {
        "AOS-S 16.11 Management and Configuration Guide, DHCP server (dhc-ser-poo)": """
            dhcp-server pool <v> > {domain-name|lease} <v>
        """,
        "AOS-S 16.10 Basic Operation Guide": """
            interface loopback <v>
            interface loopback <v> > ip address <v>
        """,
        "AOS-S 16.10 IPv6 Configuration Guide": """
            vlan <v> > ipv6 address <p>
            vlan <v> > ipv6 address <v> link-local
        """,
        "AOS-S 16.08 to 16.11 IPv6 Configuration Guides, DHCPv6 and autoconfiguration (search excerpts)": """
            vlan <v> > ipv6 address autoconfig
        """,
        "AOS-S 16.10 Multicast and Routing Guide, static routes (cnf-sta-ip-rou)": """
            ip route <p> <v> distance <v>
            ip route <p> blackhole distance <v>
        """,
        "AOS-S 16.11 Access Security Guide, password (pas)": """
            password manager user-name <v> plaintext <v>
        """,
        "AOS-S 16.11 Multicast and Routing Guide, VRRP (bas-cnf-pro)": """
            vlan <v> > vrrp vrid <v>
            vlan <v> > vrrp vrid <v> > {advertise-interval|priority|virtual-ip-address} <v>
            vlan <v> > vrrp vrid <v> > {backup|enable}
            vlan <v> > vrrp vrid <v> > no preempt-mode
        """,
        "AOS-S 16.11 Management and Configuration Guide, SNMP (snm-ser-hos-inf, cnf-snm-not-cli)": """
            snmp-server host <v> community <v> inform
            snmpv3 notify <v> tagvalue <v>
            snmpv3 params <v> user <v> sec-model ver3 message-processing ver3 priv
            snmpv3 targetaddress <v> params <v> <v> taglist <v>
        """,
        "AOS-S 16.11 Management and Configuration Guide, port trunking (tru)": """
            trunk <v> <v> lacp
        """,
    },
    "cisco_iosxe_cli": {
        "First Hop Redundancy Protocols guide, IOS XE 3S, VRRP (fhp-vrrp)": """
            interface {<v>|vlan<v>} > vrrp <v> authentication text <v>
            interface {<v>|vlan<v>} > vrrp <v> {description|track} <v>
            interface {<v>|vlan<v>} > vrrp <v> ip <v> secondary
            interface {<v>|vlan<v>} > vrrp <v> preempt
            interface {<v>|vlan<v>} > vrrp <v> timers advertise <v>
            interface {<v>|vlan<v>} > vrrp <v> track <v> decrement <v>
            interface vlan<v> > vrrp <v> {ip|priority} <v>
        """,
        "IP Addressing guide, IOS XE 17.x, VRRPv3 (m_fhrp-vrrpv3-xe)": """
            fhrp version vrrp v3
            interface {<v>|vlan<v>} > exit-vrrp
            interface {<v>|vlan<v>} > vrrp <v> address-family {ipv4|ipv6}
            interface {<v>|vlan<v>} > vrrp <v> address-family {ipv4|ipv6} > address <v> primary
            interface {<v>|vlan<v>} > vrrp <v> address-family {ipv4|ipv6} > {description|priority} <v>
            interface {<v>|vlan<v>} > vrrp <v> address-family {ipv4|ipv6} > no preempt
            interface {<v>|vlan<v>} > vrrp <v> address-family {ipv4|ipv6} > timers advertise <v>
            interface {<v>|vlan<v>} > vrrp <v> address-family {ipv4|ipv6} > track <v> decrement <v>
            interface {<v>|vlan<v>} > vrrp <v> address-family ipv6 > address <p>
        """,
        "IP Addressing guide, IOS XE 17.x, HSRP (m_fhp-hsrp-0)": """
            interface {<v>|vlan<v>} > standby <v> {ip|priority} <v>
            interface {<v>|vlan<v>} > standby <v> preempt
            interface {<v>|vlan<v>} > standby version <v>
            track <v> interface <v> line-protocol
        """,
        "IP Addressing guide, IOS XE 17.x, DHCP server (m_config-dhcp-server-xe)": """
            ip dhcp excluded-address <v> <v>
            ip dhcp pool <v>
            ip dhcp pool <v> > {default-router|dns-server|domain-name} <v>
            ip dhcp pool <v> > lease <v> <v> <v>
            ip dhcp pool <v> > network <v> <v>
            ip dhcp pool vlan<v>
            ip dhcp pool vlan<v> > {default-router|dns-server|domain-name} <v>
            ip dhcp pool vlan<v> > lease <v> <v> <v>
            ip dhcp pool vlan<v> > network <v> <v>
        """,
        "Catalyst 9500 command reference, IOS XE 17.x, VLAN and IP addressing commands": """
            interface <v> > encapsulation dot1Q <v>
            interface <v> > encapsulation dot1Q <v> native
            interface {<v>|vlan<v>} > ip address <v> <v> secondary
            interface {<v>|vlan<v>} > ipv6 mtu <v>
        """,
        "IPv6 command reference, IOS XE 3SE, Catalyst 3850": """
            interface {<v>|vlan<v>} > ipv6 address dhcp
        """,
        "Interface and hardware guide, IOS XE 17.x, tunnels (m_ir-impl-tun-xe)": """
            interface tunnel<v> > tunnel mode gre ip
            interface tunnel<v> > tunnel source vlan<v>
            ip route <v> <v> tunnel<v>
        """,
        "Catalyst 9300 configuration guides, IOS XE 17.x, RADIUS and network management": """
            radius server <v>
            radius server <v> > address ipv4 <v> auth-port <v> acct-port <v>
            radius server <v> > key <v>
            snmp-server group <v> v3 priv read <v> write <v>
            snmp-server view <v> iso included
        """,
        "SNMP command reference, IOS XE 3SE, Catalyst 3850": """
            snmp-server host <v> version <v> priv <v>
        """,
        "VRF definition in Cisco's SD-WAN qualified command list (m-appendix)": """
            vrf definition <v> > description <v>
        """,
        "IP Addressing guide, IOS XE 17.x, IPv6 stateless autoconfiguration (m_ip6-statlss-auto-xe)": """
            interface {<v>|vlan<v>} > ipv6 address autoconfig
        """,
        "IPv6 command reference, IOS, ipv6 address link-local (ipv6-i1)": """
            interface {<v>|vlan<v>} > ipv6 address <p> link-local
        """,
        "Catalyst 9600 IP addressing services, IOS XE 17.15, DHCP client on a VLAN interface": """
            interface vlan<v> > ip address dhcp
        """,
        "Catalyst 9600 BGP EVPN VXLAN guide, IOS XE 17.18, layer 2 overlay": """
            interface nve<v> > member vni <v> ingress-replication
        """,
        "Security command reference, IOS XE 3SE, Catalyst 3850": """
            username <v> secret <v> <v>
        """,
        "Cisco's SD-WAN qualified command list, IP commands (m-ip-commands)": """
            interface {<v>|vlan<v>} > ip mtu <v>
        """,
    },
    "cisco_iosxr": {
        "IP Addresses and Services command reference, XR 12000 and 8000": """
            domain name-server <v>
            interface <v> > ipv4 address <v> <v> secondary
            interface <v> > {ipv4|ipv6} mtu <v>
            vrf <v> > description <v>
        """,
        "Interface guide, NCS 5000, 802.1Q VLAN interfaces": """
            interface <v> > encapsulation dot1q <v> second-dot1q <v>
        """,
        "System Management command reference, CRS 5.1 and XR 12000 4.3": """
            clock timezone <v> <v>
            logging <v>
            snmp-server community <v> RO
            snmp-server {contact|location} <v>
            snmp-server host <v> {informs|traps} version 2c <v> udp-port <v>
        """,
        "IP Addresses command reference, ASR 9000, network stack": """
            interface <v> > ipv6 address <v> link-local
        """,
    },
    "cisco_nxos": {
        "Nexus 9000 configuration guides, Fundamentals and System Management": """
            clock timezone <v> <v> <v>
            {logging|ntp} server <v>
            snmp-server host <v> informs version 2c <v>
            snmp-server host <v> traps version <v> priv <v>
            snmp-server user <v> <v> auth sha <v> priv aes-128 <v>
            snmp-server user <v> <v> auth sha <v> priv aes-128 <v> engineID <v>
            snmp-server user <v> <v> auth sha <v> priv aes-128 <v> localizedkey
            snmp-server user <v> network-admin auth sha <v> priv aes-128 <v>
            snmp-server user <v> network-admin auth sha <v> priv aes-128 <v> localizedkey
        """,
        "Nexus 9000 configuration guides, Unicast Routing": """
            feature vrrp
            interface <v> > hsrp <v>
            interface <v> > hsrp <v> > {ip|priority} <v>
            interface <v> > hsrp <v> > preempt
            interface <v> > hsrp version <v>
            interface {<v>|vlan<v>} > ip address <p> secondary
            interface {<v>|vlan<v>} > vrrp <v>
            interface {<v>|vlan<v>} > vrrp <v> > {address|advertisement-interval|priority} <v>
            interface {<v>|vlan<v>} > vrrp <v> > authentication text <v>
            interface {<v>|vlan<v>} > vrrp <v> > no shutdown
            ip name-server <v>
        """,
        "Nexus 9000 configuration guides, Interfaces": """
            interface <v> > channel-group <v> mode on
            interface <v> > encapsulation dot1q <v>
            interface {<v>|vlan<v>} > ip address dhcp
            interface {<v>|vlan<v>} > ipv6 link-local <v>
            interface vlan<v> > ipv6 address <p>
        """,
        "Nexus 9000 Interfaces guide 7.x and 10.7(x), DHCP client (search excerpts)": """
            interface <v> > ipv6 address use-link-local-only
            interface {<v>|vlan<v>} > ipv6 address dhcp
        """,
        "Nexus 9000 configuration guides, VXLAN": """
            interface nve<v> > member vni <v> > ingress-replication protocol static
            interface nve<v> > member vni <v> > ingress-replication protocol static > peer-ip <v>
        """,
        "NX-API REST SDK guide, Configuring VRFs (its CLI column)": """
            vrf context <v> > description <v>
        """,
        "Nexus 9000 Unicast Routing guide 10.6(x), Configure VRRPv3, and command reference "
        "10.1(x), A and P commands (pages read, December 2026)": """
            feature vrrpv3
            interface {<v>|vlan<v>} > vrrpv3 <v> address-family ipv4
            interface {<v>|vlan<v>} > vrrpv3 <v> address-family ipv4 > address <v> primary
            interface {<v>|vlan<v>} > vrrpv3 <v> address-family ipv4 > preempt
        """,
        "NX-API REST SDK guide 10.6(x), Configuring VRRPv3, its CLI example of a group of IPv6 "
        "addresses, and command reference 10.2(x) and 10.5(x), A commands (pages read, December "
        "2026)": """
            interface {<v>|vlan<v>} > vrrpv3 <v> address-family ipv6
            interface {<v>|vlan<v>} > vrrpv3 <v> address-family ipv6 > address <v>
            interface {<v>|vlan<v>} > vrrpv3 <v> address-family ipv6 > address <v> primary
            interface {<v>|vlan<v>} > vrrpv3 <v> address-family ipv6 > no preempt
            interface {<v>|vlan<v>} > vrrpv3 <v> address-family ipv6 > priority <v>
        """,
    },
    "dell_os10": {
        "OS10 User Guide 10.5, interfaces and VRRP": """
            interface <v> > vrrp-group <v>
            interface <v> > vrrp-group <v> > no preempt
            interface <v> > vrrp-group <v> > {priority|virtual-address} <v>
            interface {<v>|vlan<v>} > ip address <p> secondary
            interface {<v>|vlan<v>} > ipv6 address <p> link-local
            interface {<v>|vlan<v>} > vrrp-group <v> > advertise-interval <v>
            interface vlan<v> > ip address dhcp
        """,
        "OS10 User Guide 10.5.1 and 10.5.4, IPv6 addresses (search excerpts)": """
            interface vlan<v> > ipv6 address autoconfig
            interface {<v>|vlan<v>} > ipv6 address dhcp
        """,
        "OS10 User Guide 10.5.4 and 10.6.0, ip route": """
            ip route <p> <v> <v>
            ip route <p> <v> interface ethernet <v>
            ip route <p> interface null <v> <v>
            ip route vrf <v> <p> <v>
        """,
        "OS10 User Guide 10.5, system management and SNMP": """
            ip domain-name <v>
            snmp-server community <v> {ro|rw}
            snmp-server group <v> <v> priv read <v> write <v>
            snmp-server host <v> {informs|traps} version 2c <v>
            username <v> password <v> role <v> priv-lvl <v>
        """,
    },
    "fortigate_cli": {
        # ``config vrrp > edit > set version <v>``: a search of
        # docs.fortinet.com (December 2026) returned this page for FortiOS
        # 6.4.4 to 8.0.0, quoting ``set version [2|3]`` under ``config
        # vrrp`` and no version under ``config vrrp6``.  Opened, the page
        # did not render its table, so what the table says of a default
        # was not read, and FortiOS's row of ``VRRP_VERSION_NOT_STATED``
        # stays None: a search's summary is not the page's text.
        "FortiOS CLI reference, config system interface": """
            config system interface > edit > config ipv6 > config ip6-extra-addr
            config system interface > edit > config ipv6 > config ip6-extra-addr > edit <p>
            config system interface > edit > config ipv6 > config vrrp6
            config system interface > edit > config ipv6 > config vrrp6 > edit <v>
            config system interface > edit > config ipv6 > config vrrp6 > edit > set adv-interval <v>
            config system interface > edit > config ipv6 > config vrrp6 > edit > set preempt disable
            config system interface > edit > config ipv6 > config vrrp6 > edit > set priority <v>
            config system interface > edit > config ipv6 > config vrrp6 > edit > set status enable
            config system interface > edit > config ipv6 > config vrrp6 > edit > set vrip6 <v>
            config system interface > edit > config ipv6 > set autoconf enable
            config system interface > edit > config secondaryip
            config system interface > edit > config secondaryip > edit <v>
            config system interface > edit > config secondaryip > edit > set ip <v> <v>
            config system interface > edit > config vrrp
            config system interface > edit > config vrrp > edit <v>
            config system interface > edit > config vrrp > edit > set adv-interval <v>
            config system interface > edit > config vrrp > edit > set preempt disable
            config system interface > edit > config vrrp > edit > set priority <v>
            config system interface > edit > config vrrp > edit > set status enable
            config system interface > edit > config vrrp > edit > set version <v>
            config system interface > edit > config vrrp > edit > set vrip <v>
            config system interface > edit > set lacp-mode static
            config system interface > edit > set secondary-IP enable
        """,
        "FortiOS CLI reference, config router static": """
            config router static > edit > set comment <v>
        """,
        "FortiOS CLI reference, config system admin": """
            config system admin > edit > set password <v>
        """,
        "FortiOS CLI reference, config system dns": """
            config system dns > set domain <v>
        """,
        "FortiOS CLI reference, config system snmp community and user": """
            config system snmp community > edit > config hosts > edit > set host-type query
            config system snmp user > edit > set auth-proto sha
            config system snmp user > edit > set {auth-pwd|notify-hosts|priv-pwd} <v>
            config system snmp user > edit > set priv-proto aes
        """,
        "FortiOS CLI reference, config user radius": """
            config user radius > edit > set secret <v>
        """,
    },
    "juniper_junos": {
        "DHCP User Guide, DHCP server configuration, and CLI reference, dhcp-attributes": """
            set access address-assignment pool <v> family inet dhcp-attributes domain-name <v>
            set access address-assignment pool <v> family inet dhcp-attributes maximum-lease-time <v>
            set access address-assignment pool <v> family inet dhcp-attributes name-server <v>
            set access address-assignment pool <v> family inet dhcp-attributes router <v>
            set access address-assignment pool <v> family inet range <v> high <v>
            set access address-assignment pool <v> family inet range <v> low <v>
            set system services dhcp-local-server group <v> interface <v>
            set system services dhcp-local-server group <v> interface irb.<v>
        """,
        "Interfaces guides: 802.1Q VLANs, dual tags, MTU, GRE tunnels": """
            set interfaces <v> {flexible-vlan-tagging|stacked-vlan-tagging}
            set interfaces <v> native-vlan-id <v>
            set interfaces <v> unit <v> tunnel {destination|source} <v>
            set interfaces <v> unit <v> vlan-tags outer <v> inner <v>
            set interfaces {<v>|irb} unit <v> family inet6 mtu <v>
            set interfaces irb unit <v> description <v>
            set interfaces irb unit <v> family inet mtu <v>
        """,
        "Enhanced Layer 2 Software (getting-started-els), and vlans statement": """
            set interfaces <v> unit <v> family ethernet-switching interface-mode access
            set vlans <v> description <v>
        """,
        "Security devices, DHCP client and DHCPv6 client": """
            set interfaces {<v>|irb} unit <v> family inet dhcp
            set interfaces {<v>|irb} unit <v> family inet6 dhcpv6-client client-type autoconfig
            set interfaces irb unit <v> family inet6 dhcpv6-client client-ia-type ia-na
            set interfaces irb unit <v> family inet6 dhcpv6-client client-identifier duid-type duid-ll
            set interfaces irb unit <v> family inet6 dhcpv6-client client-type stateful
        """,
        "High Availability guide, Configuring VRRP, and the vrrp-group statement": """
            set interfaces {<v>|irb} unit <v> family inet address <p> vrrp-group <v> advertise-interval <v>
            set interfaces {<v>|irb} unit <v> family inet address <p> vrrp-group <v> authentication-key <v>
            set interfaces {<v>|irb} unit <v> family inet address <p> vrrp-group <v> authentication-type simple
            set interfaces {<v>|irb} unit <v> family inet address <p> vrrp-group <v> no-preempt
            set interfaces {<v>|irb} unit <v> family inet address <p> vrrp-group <v> preempt
            set interfaces {<v>|irb} unit <v> family inet address <p> vrrp-group <v> priority <v>
            set interfaces {<v>|irb} unit <v> family inet address <p> vrrp-group <v> track interface <v>
            set interfaces {<v>|irb} unit <v> family inet address <p> vrrp-group <v> track interface <v> \
                priority-cost <v>
            set interfaces {<v>|irb} unit <v> family inet address <p> vrrp-group <v> virtual-address <v>
            set interfaces {<v>|irb} unit <v> family inet6 address <p> vrrp-inet6-group <v> inet6-advertise-interval <v>
            set interfaces {<v>|irb} unit <v> family inet6 address <p> vrrp-inet6-group <v> no-preempt
            set interfaces {<v>|irb} unit <v> family inet6 address <p> vrrp-inet6-group <v> preempt
            set interfaces {<v>|irb} unit <v> family inet6 address <p> vrrp-inet6-group <v> priority <v>
            set interfaces {<v>|irb} unit <v> family inet6 address <p> vrrp-inet6-group <v> track interface <v> \
                priority-cost <v>
            set interfaces {<v>|irb} unit <v> family inet6 address <p> vrrp-inet6-group <v> virtual-inet6-address <v>
            set interfaces {<v>|irb} unit <v> family inet6 address <p> vrrp-inet6-group <v> \
                virtual-link-local-address <v>
        """,
        "High Availability guide, the version-3 statement at [edit protocols vrrp] (Junos OS 12.2 and later) "
        "(page read, December 2026)": """
            set protocols vrrp <v>
        """,
        "High Availability guide, Configuring VRRP (under VRRPv3 the interval is set with fast-interval, "
        "not advertise-interval), and the fast-interval statement (pages read, December 2026)": """
            set interfaces {<v>|irb} unit <v> family inet address <p> vrrp-group <v> fast-interval <v>
        """,
        "EVPN guide, the instance-type and mac-vrf statements, and a validated design's leaf configuration": """
            set routing-instances <v> instance-type mac-vrf
        """,
        "Routing policy guide, static route selection": """
            set routing-options static route <p> discard
            set routing-options static route <p> preference <v>
        """,
        "Network Management guide, SNMPv3 (configure-snmpv3), and the snmp hierarchy": """
            set snmp community <v> clients <p>
            set snmp community <v> clients default restrict
            set snmp v3 notify <v> tag <v>
            set snmp v3 notify <v> type trap
            set snmp v3 target-address <v> {address|tag-list|target-parameters} <v>
            set snmp v3 target-parameters <v> parameters message-processing-model v3
            set snmp v3 target-parameters <v> parameters security-level privacy
            set snmp v3 target-parameters <v> parameters security-model usm
            set snmp v3 target-parameters <v> parameters security-name <v>
            set snmp v3 usm local-engine user <v> authentication-sha authentication-key <v>
            set snmp v3 usm local-engine user <v> authentication-sha authentication-password <v>
            set snmp v3 usm local-engine user <v> privacy-aes128 privacy-key <v>
            set snmp v3 usm local-engine user <v> privacy-aes128 privacy-password <v>
            set snmp v3 vacm access group <v> default-context-prefix security-model usm security-level privacy \
                notify-view <v>
            set snmp v3 vacm access group <v> default-context-prefix security-model usm security-level privacy \
                write-view <v>
        """,
    },
    "mikrotik_routeros": {
        "RouterOS documentation, GRE": """
            interface gre > add > {local-address=|name=|remote-address=}
        """,
        "RouterOS documentation, VRRP": """
            interface vrrp > add > authentication=
            interface vrrp > add > interface=
            interface vrrp > add > interval=
            interface vrrp > add > name=
            interface vrrp > add > password=
            interface vrrp > add > preemption-mode=
            interface vrrp > add > priority=
            interface vrrp > add > v3-protocol=
            interface vrrp > add > version=
            interface vrrp > add > vrid=
        """,
        "RouterOS manual, CLI reference, ip/route": """
            ip route > add > distance=
        """,
        "RouterOS manual, CLI reference, snmp/community": """
            snmp community > add > write-access=
        """,
        "RouterOS manual, Securing your router": """
            user > add > address=
        """,
        "RouterOS manual, Scripting (what every `add` takes)": """
            interface gre > add > comment=
        """,
    },
    "opnsense": {
        "OPNsense 26.7.11, `getDefaultGW` in `Routing/Gateways.php`; the manual, Gateways, "
        "`Mark Gateway as Down`": """
            opnsense > gateways > gateway_item > force_down
        """,
    },
    "vyos": {
        "VyOS documentation, Ethernet and bonding interfaces": """
            set interfaces bonding <v> mode round-robin
            set interfaces ethernet <v> address dhcpv6
            set interfaces ethernet <v> ipv6 address autoconf
        """,
        "VyOS documentation, Tunnel and VXLAN interfaces": """
            set interfaces tunnel tun<v>
            set interfaces tunnel tun<v> {address|remote|source-address} <v>
            set interfaces tunnel tun<v> encapsulation gre
            set interfaces vxlan vxlan<v> group <v>
            set interfaces vxlan vxlan<v> source-interface lo
        """,
        "VyOS documentation, Static routes": """
            set protocols static route <p> blackhole
            set protocols static route <p> blackhole distance <v>
            set protocols static route <p> interface tun<v>
        """,
        "VyOS documentation, SNMP service": """
            set service snmp community <v> network <p>
            set service snmp trap-target <v>
            set service snmp trap-target <v> community <v>
            set service snmp v3 group <v> mode rw
            set service snmp v3 group <v> seclevel priv
            set service snmp v3 group <v> view <v>
            set service snmp v3 {group|trap-target|view} <v>
            set service snmp v3 trap-target <v> auth type sha
            set service snmp v3 trap-target <v> {auth|privacy}
            set service snmp v3 trap-target <v> {auth|privacy} encrypted-password <v>
            set service snmp v3 trap-target <v> privacy type aes
            set service snmp v3 trap-target <v> type trap
            set service snmp v3 trap-target <v> user <v>
            set service snmp v3 {trap-target|user} <v> {auth|privacy} plaintext-password <v>
            set service snmp v3 view <v> oid <v>
        """,
        "VyOS documentation, VRF": """
            set vrf name <v> protocols
            set vrf name <v> protocols static
            set vrf name <v> protocols static route <p>
            set vrf name <v> protocols static route <p> next-hop <v>
        """,
    },
}

#: target -> what was looked for and not found -> the forms.
NOT_ESTABLISHED: dict[str, dict[str, str]] = {
    "arista_eos": {
        "Arista's `ipv6 address` has no `dhcp`; written only where an EOS config stated it": """
            interface {<v>|vlan<v>} > ipv6 address dhcp
        """,
        "the manual gives the DHCP server for routed, VLAN and LAG interfaces; the line that "
        "turns it on there was in no result of two searches": """
            interface {<v>|vlan<v>} > dhcp server ipv4
        """,
        "a committed config has the line on a port; on a VLAN interface it was in no result": """
            interface vlan<v> > ip address dhcp
        """,
        "an example of the manual sets a link-local address on a port; its page on IPv6 says one "
        "cannot be configured": """
            interface vlan<v> > ipv6 address <p> link-local
        """,
    },
    "aruba_aoscx": {
        "the guide's syntax takes a next hop or an interface; the two together were in no result": """
            ip route <p> <v> <v>
        """,
        "a loopback is created with its address; `no shutdown` under one was in no result": """
            interface loopback <v> > no shutdown
        """,
    },
    "aruba_aoss": {
        "the guide's examples are `snmp-server community <name> operator restricted`, in small "
        "letters; the switch's printout has `Operator` where a community states no access": """
            snmp-server community <v> Operator
            snmp-server community <v> Operator unrestricted
        """,
        "the guide has `snmp-server host <address> <community>`; `community <name>` is shown with "
        "`inform` after it": """
            snmp-server host <v> community <v>
        """,
        "the guide has the line `router vrrp ipv4 enable`; the context is as a 16.11 printout "
        "that is not among the committed configs had it": """
            router vrrp
            router vrrp > ipv4 enable
        """,
        "the guides give an IPv6 address to a VLAN; a routed port with one was in no result": """
            interface <v> > ipv6 address <v> link-local
        """,
    },
    "cisco_iosxe_cli": {
        "a committed config has the line on a port; on a VLAN interface it was not looked up": """
            interface vlan<v> > {description|mtu} <v>
        """,
    },
    "cisco_nxos": {
        "Cisco's syntax lists `engineID` and `localizedkey` as options of the line; the order "
        "written here was in no result": """
            snmp-server user <v> <v> auth sha <v> priv aes-128 <v> localizedkey engineID <v>
        """,
        "a loopback is created with its address; `no shutdown` under one was in no result": """
            interface loopback<v> > no shutdown
        """,
        "the 10.6(x) guide gives `shutdown` in a vrrpv3 group's mode; the S commands of the "
        "10.1(x) and 10.3(x) references, which would print `[no] shutdown` there, were cut off "
        "before it, and no printed running-config with the line was seen": """
            interface {<v>|vlan<v>} > vrrpv3 <v> address-family {ipv4|ipv6} > no shutdown
        """,
    },
    "juniper_junos": {
        "an interface that states nothing, as a name alone": """
            set interfaces <v>
        """,
    },
    "opnsense": {
        "the settings of the net-snmp plugin, whose model was not read": """
            opnsense > OPNsense > netsnmp
            opnsense > OPNsense > netsnmp > general
            opnsense > OPNsense > netsnmp > general > {community|enabled|syscontact|syslocation}
        """,
    },
    "vyos": {
        "the page has `next-hop <address>` and `interface <name>`, each with its own options; an "
        "interface under a next hop was in no result of three searches": """
            set protocols static route <p> next-hop <v> interface <v>
        """,
    },
}

#: target -> the forms that stand in this project's own config of the
#: platform and nowhere else: nobody has looked them up.  They are what
#: was left when this module was written, and a new form does not go
#: here: it is looked up, and goes in one of the two tables above.
OURS_ALONE: dict[str, str] = {
    "arista_eos": """
        clock timezone <v>
        dhcp server > subnet <p> > lease time <v> days <v> hours <v> minutes
        interface <v> > switchport mode access
        interface <v> > switchport trunk native vlan <v>
        snmp-server {contact|location} <v>
    """,
    "aruba_aoscx": """
        interface <v> > vlan trunk {allowed|native} <v>
        interface vlan <v> > no shutdown
    """,
    "aruba_aoss": """
        interface <v> > {enable|routing}
        interface <v> > ipv6 address <p>
        {interface|vlan} <v> > ip address <p>
        ip dns domain-name <v>
        radius-server host <v> key <v>
        snmp-server location <v>
        snmpv3 enable
        snmpv3 group <v> user <v> sec-model ver3
        snmpv3 user <v> auth sha <v> priv aes <v>
        sntp server priority <v> <v>
        sntp unicast
        timesync sntp
    """,
    "cisco_iosxe_cli": """
        clock timezone <v> <v> <v>
        interface <v> > switchport voice vlan <v>
        interface vlan<v> > ipv6 address <p>
        ip name-server <v>
        ip route vrf <v> <v> <v> <v>
        ntp server <v>
        snmp-server community <v> {RO|RW}
        snmp-server {contact|location} <v>
        snmp-server user <v> <v> v3 auth sha <v> priv aes <v> <v>
    """,
    "cisco_iosxr": """
        router static > address-family ipv4 unicast > <p> <v> <v>
    """,
    "cisco_nxos": """
        ip route <p> <v> <v>
        snmp-server {community|location} <v>
        vrf context <v> > address-family ipv4 unicast > route-target export <v>
    """,
    "dell_os10": """
        interface <v> > channel-group <v> mode on
        interface {<v>|vlan<v>} > ipv6 address <p>
    """,
    "fortigate_cli": """
        config system interface > edit > set mtu <v>
        config system interface > edit > set mtu-override enable
        config system ntp > config ntpserver
        config system ntp > config ntpserver > edit <v>
        config system ntp > config ntpserver > edit > set server <v>
        config system snmp community > edit > config hosts > edit > set ip <v>
        config system snmp user > edit <v>
        config system snmp user > edit > set {auth-pwd|priv-pwd} ENC <v>
        config system snmp user > edit > set security-level auth-priv
    """,
    "juniper_junos": """
        set routing-instances <v> vrf-target {export|import} <v>
        set snmp community <v> authorization {read-only|read-write}
        set snmp contact <v>
        set snmp trap-group <v> targets <v>
        set switch-options vxlan-port <v>
    """,
    "mikrotik_routeros": """
        interface bonding > add > mode=
        interface bonding > add > name=
        interface bonding > add > slaves=
        ip route > add > comment=
        ip route > add > dst-address=
        ip route > add > gateway=
        ipv6 address > add > address=
        ipv6 address > add > interface=
        radius > add > address=
        radius > add > secret=
        radius > add > service=
        snmp community > add > authentication-password=
        snmp community > add > authentication-protocol=
        snmp community > add > encryption-password=
        snmp community > add > encryption-protocol=
        snmp community > add > name=
        snmp community > add > security=
    """,
    "opnsense": """
        opnsense > laggs > lagg > {laggif|members|proto}
        opnsense > staticroutes > route > {descr|gateway|network}
        opnsense > system > authserver
        opnsense > system > authserver > {host|name|radius_acct_port|radius_auth_port|radius_secret|type}
    """,
    "vyos": """
        set interfaces bonding <v>
        set interfaces bonding <v> {address|mode} <v>
        set interfaces bonding <v> member
        set interfaces bonding <v> member interface <v>
        set interfaces ethernet <v> address dhcp
        set interfaces ethernet <v> {mtu|vif|vrf} <v>
        set interfaces ethernet <v> vif <v> address <v>
        set interfaces loopback lo address <v>
        set interfaces vxlan vxlan<v> {port|source-address} <v>
        set protocols static route <p> next-hop <v> distance <v>
        set vrf
        set vrf name <v>
        set vrf name <v> table <v>
    """,
}


def _expand(row: str) -> list[str]:
    """*row* with each word of its first ``{a|b}`` in turn, and so on."""
    m = re.search(r"\{([^{}]*)\}", row)
    if m is None:
        return [row]
    return [
        done for word in m.group(1).split("|")
        for done in _expand(row[:m.start()] + word + row[m.end():])
    ]


def _rows(*texts: str) -> list[str]:
    """The forms of *texts*, one a line."""
    return [
        done for text in texts for row in text.splitlines() if row.strip()
        for done in _expand(" ".join(row.split()))
    ]


def _known_rows(target: str) -> list[str]:
    return _rows(
        *DOCUMENTED[target].values(), *NOT_ESTABLISHED.get(target, {}).values(),
        OURS_ALONE.get(target, ""),
    )


def known(target: str) -> set[str]:
    return set(_known_rows(target))


def unknown(target: str, text: str) -> set[str]:
    """The forms of *text* that are of none of the four kinds."""
    return {
        wanted for wanted in {form(line) for line in READERS[target](text)}
        if wanted not in known(target) and not stands(target, wanted)
    }


# ---------------------------------------------------------------------------
# The tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("target", TARGETS)
def test_every_form_is_printed_or_looked_up(target: str) -> None:
    """A form that is new here: find it on a page of the vendor's, and
    write it in :data:`DOCUMENTED` with the page, or in
    :data:`NOT_ESTABLISHED` with what was looked for."""
    measured = unproved(target)
    new = sorted(measured - known(target))
    gone = sorted(known(target) - measured)
    assert not new, "\n".join(f"{f}    e.g. {' > '.join(_written(target)[f])}" for f in new)
    assert not gone, "no longer written, or now in a committed config:\n" + "\n".join(gone)


@pytest.mark.parametrize("target", TARGETS)
def test_a_form_is_in_one_table_once(target: str) -> None:
    rows = _known_rows(target)
    assert sorted(rows) == sorted(set(rows))


@pytest.mark.parametrize("target", sorted(OURS_ALONE))
def test_a_form_of_ours_alone_stands_in_our_own_config(target: str) -> None:
    """The third table is no place for a form nothing vouches for: each of
    its forms is in the config this project wrote for the platform."""
    assert [f for f in _rows(OURS_ALONE[target]) if not stands(target, f, ours=True)] == []


def test_the_tables_name_the_public_codecs() -> None:
    assert set(DOCUMENTED) == set(TARGETS) == set(READERS)
    assert set(NOT_ESTABLISHED) | set(OURS_ALONE) <= set(TARGETS)
    assert set(NOT_ASKED) <= set(list_public_codecs())


@pytest.mark.parametrize("target", TARGETS)
def test_most_of_what_is_written_is_printed(target: str) -> None:
    """The reader and the committed configs meet: were a reader to give
    blocks the configs do not have, every form would be unproved."""
    forms = _written(target)
    assert len(forms) >= 40
    assert len(unproved(target)) < 0.7 * len(forms)


#: Lines that were written, and are not of the platform.
_PAST = {
    "aruba_aoss": (
        "vlan 10\n   ipv6 address fe80::7/64\n   ipv6 address fe80::7/64 link-local\n   exit\n",
        "vlan <v> > ipv6 address <p> link-local",
    ),
    "arista_eos": (
        "interface Vlan10\n   ipv6 address autoconfig\n",
        "interface vlan<v> > ipv6 address autoconfig",
    ),
    "aruba_aoscx": (
        "interface vlan 10\n    mtu 9000\n",
        "interface vlan <v> > mtu <v>",
    ),
    "cisco_iosxr": (
        "interface GigabitEthernet0/0/0/1\n ipv6 address fe80::7/64 link-local\n!\n",
        "interface <v> > ipv6 address <p> link-local",
    ),
    "cisco_nxos": (
        "interface Ethernet1/1\n  ipv6 address fe80::7/64 link-local\n",
        "interface <v> > ipv6 address <p> link-local",
    ),
    "cisco_iosxe_cli": (
        "interface GigabitEthernet0/1\n vrrp 7 ipv6 2001:db8:7::fe\n",
        "interface <v> > vrrp <v> ipv6 <v>",
    ),
    "dell_os10": (
        "snmp-server view all-objects iso included\n",
        "snmp-server view <v> iso included",
    ),
    "fortigate_cli": (
        'config system interface\n    edit "port1"\n        config vrrp\n            edit 7\n'
        "                set vrip6 2001:db8:7::fe\n            next\n        end\n    next\nend\n",
        "config system interface > edit > config vrrp > edit > set vrip6 <v>",
    ),
    "juniper_junos": (
        "set interfaces irb unit 10 family inet address 10.7.7.1/24 vrrp-group 7 description \"x y\"\n",
        "set interfaces irb unit <v> family inet address <p> vrrp-group <v> description <v>",
    ),
}


@pytest.mark.parametrize("target", sorted(_PAST))
def test_a_line_that_was_written_wrong_is_unknown(target: str) -> None:
    text, wanted = _PAST[target]
    assert wanted in unknown(target, text)


@pytest.mark.parametrize(("line", "wanted"), [
    (("interface Vlan10", "ip address 10.7.7.1/24 secondary"), "interface vlan<v> > ip address <p> secondary"),
    (("interface Ethernet1/1", "ipv6 link-local fe80::7"), "interface <v> > ipv6 link-local <v>"),
    (("interface 1/1/1", "no shutdown"), "interface <v> > no shutdown"),
    (("interface nve1", "member vni 10077 associate-vrf"), "interface nve<v> > member vni <v> associate-vrf"),
    (("set interfaces irb unit 10 family inet6 mtu 1466",), "set interfaces irb unit <v> family inet6 mtu <v>"),
    (("set vlans V10 l3-interface irb.10",), "set vlans <v> l3-interface irb.<v>"),
    (("snmp-server view all-objects iso included",), "snmp-server view <v> iso included"),
    (("username zzuser privilege 15 role network-admin",), "username <v> privilege <v> role <v>"),
    (("config system admin",), "config system admin"),
    (("set description 'two words'",), "set description <v>"),
    (("clock timezone UTC",), "clock timezone <v>"),
])
def test_the_form_of_a_line(line: Line, wanted: str) -> None:
    assert form(line) == wanted
    assert _fits(line, wanted)


@pytest.mark.parametrize(("line", "wanted"), [
    # A VLAN interface's line does not vouch for a port's, nor a port's for it.
    (("interface Vlan10", "mtu 9000"), "interface <v> > mtu <v>"),
    (("interface Ethernet1", "mtu 9000"), "interface vlan<v> > mtu <v>"),
    (("set interfaces irb unit 0 family inet",), "set interfaces <v> unit <v> family inet"),
    # Another keyword, another block, a word more.
    (("interface Ethernet1", "ipv6 address autoconfig"), "interface <v> > ipv6 address auto-config"),
    (("ip address 10.7.7.1/24",), "interface <v> > ip address <p>"),
    (("interface Ethernet1", "ip address 10.7.7.1/24 secondary"), "interface <v> > ip address <p>"),
    # An address with its length does not vouch for one without, nor the other way.
    (("interface Ethernet1", "ipv6 address fe80::7/64 link-local"), "interface <v> > ipv6 address <v> link-local"),
    (("interface Ethernet1", "ipv6 address fe80::7 link-local"), "interface <v> > ipv6 address <p> link-local"),
])
def test_a_line_that_is_not_of_the_form(line: Line, wanted: str) -> None:
    assert not _fits(line, wanted)


def test_a_name_somebody_chose_is_a_value() -> None:
    """A committed config names its interfaces and views as its owner
    likes; the form a codec writes has a value there."""
    assert _fits(('edit "wan"',), "edit <v>")
    assert _fits(("interface mgmt", "no shutdown"), "interface <v> > no shutdown")
    assert _fits(("snmp-server view restricted iso included",), "snmp-server view <v> iso included")


_READ = {
    "arista_eos": (
        "! a comment\ninterface Ethernet1\n   no switchport\n   exit\nrouter bgp 65000\n"
        "   vrf A\n      rd 1:1\n   maximum-paths 4\nend\n",
        [("interface Ethernet1",), ("interface Ethernet1", "no switchport"), ("router bgp 65000",),
         ("router bgp 65000", "vrf A"), ("router bgp 65000", "vrf A", "rd 1:1"),
         ("router bgp 65000", "maximum-paths 4"), ("end",)],
    ),
    "fortigate_cli": (
        'config system interface\n    edit "port1"\n        set mtu 9000\n        config ipv6\n'
        "            set ip6-mode dhcp\n        end\n        set role lan\n    next\nend\nconfig system dns\nend\n",
        [("config system interface",), ("config system interface", 'edit "port1"'),
         ("config system interface", "edit", "set mtu 9000"),
         ("config system interface", "edit", "config ipv6"),
         ("config system interface", "edit", "config ipv6", "set ip6-mode dhcp"),
         ("config system interface", "edit", "set role lan"), ("config system dns",)],
    ),
    "juniper_junos": ("# x\nset system host-name r1\n", [("set system host-name r1",)]),
    "mikrotik_routeros": (
        "/interface vrrp\nadd interface=ether1 name=\"a=b\" \\\n    vrid=7\n/ip route add distance=5\n",
        [("interface vrrp", "add", "interface="), ("interface vrrp", "add", "name="),
         ("interface vrrp", "add", "vrid="), ("ip route", "add", "distance=")],
    ),
    "opnsense": (
        "<opnsense><interfaces><lan><if>igb0</if></lan></interfaces></opnsense>",
        [("opnsense",), ("opnsense", "interfaces"), ("opnsense", "interfaces", "zone0"),
         ("opnsense", "interfaces", "zone0", "if")],
    ),
    "vyos": (
        "interfaces {\n    ethernet eth0 {\n        address dhcp\n    }\n}\n",
        [("set interfaces",), ("set interfaces ethernet eth0",), ("set interfaces ethernet eth0 address dhcp",)],
    ),
}


@pytest.mark.parametrize("target", sorted(_READ))
def test_what_a_reader_makes_of_a_text(target: str) -> None:
    text, lines = _READ[target]
    assert list(READERS[target](text)) == lines


def test_a_row_with_two_words_is_two_forms() -> None:
    assert _expand("a {b|c} d {e|f}") == ["a b d e", "a b d f", "a c d e", "a c d f"]
    assert _expand("a <v>") == ["a <v>"]
