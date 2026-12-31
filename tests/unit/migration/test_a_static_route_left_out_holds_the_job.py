"""
A static route the source has in force and the output does not is said,
and the job is ``partial``.

Up to 0.9.0 a parser that met a static route it has no form for -- a
route of a routing table of its own, one that answers with an ICMP
error, one whose line it does not read -- left the route out under a row
the job did not count, or under no row at all.  The job said
``completed``, and the traffic of the missing route went wherever the
default route took it.

``docs/CAPABILITIES.md`` lists each row such a route gets.  This module
takes the list from the document: every entry has a config here that
makes its row, and that job is ``partial`` where the same config without
the route is ``completed``.  The second half asks the renderers: a route
the output of a target does not give back is in a job that is not
``completed``, whichever renderer left it out.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import NamedTuple

import pytest

import netcanon
from netcanon.migration._tier3_detection import holds_the_job
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob, MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_a_login_server_not_in_the_output import _CONFIG

pytestmark = pytest.mark.unit

_REPO = Path(__file__).resolve().parents[3]
_CAPABILITIES = _REPO / "docs" / "CAPABILITIES.md"

PUBLIC = list_public_codecs()

#: What the config of a source ends in, where that has to stay last.
_TAILS = {
    "arista_eos": "end\n", "cisco_iosxe_cli": "end\n", "cisco_iosxr": "end\n",
    "cisco_iosxe": "</data>", "opnsense": "</opnsense>",
}

#: A clean NETCONF document of one routed port.
_DOCUMENT = (
    '<data xmlns="urn:ietf:params:xml:ns:netconf:base:1.0">'
    '<interfaces xmlns="http://openconfig.net/yang/interfaces"><interface>'
    "<name>GigabitEthernet1/0/1</name><config><name>GigabitEthernet1/0/1</name>"
    '<type xmlns:ianaift="urn:ietf:params:xml:ns:yang:iana-if-type">ianaift:ethernetCsmacd</type>'
    "<enabled>true</enabled></config></interface></interfaces></data>"
)


def _config(source: str, statement: str) -> str:
    """The clean config of *source* with *statement* after its interfaces."""
    text = _DOCUMENT if source == "cisco_iosxe" else _CONFIG[source].format("")
    tail = _TAILS.get(source, "")
    assert text.endswith(tail)
    return text[: len(text) - len(tail)] + statement + tail


def _job(source: str, statement: str, target: str) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), _config(source, statement), port_rename_map={},
    )


class Case(NamedTuple):
    """A static route, and the entry of the document its row is under."""

    #: The entry, as ``docs/CAPABILITIES.md`` writes it.
    entry: str
    source: str
    #: The lines that state the route.
    route: str
    #: What of the route no output may hold; ``""`` where the route is
    #: in the output, without what one of its words asks for.
    gone: str = "203.0.113."
    #: Lines the route needs, which the config without it has as well.
    beside: str = ""


def _xr(leaf: str) -> str:
    return f"router static\n address-family ipv4 unicast\n  {leaf}\n !\n!\n"


def _fortios(*settings: str) -> str:
    lines = "".join(f"        set {setting}\n" for setting in settings)
    return f"config router static\n    edit 1\n{lines}    next\nend\n"


def _vyos(*lines: str) -> str:
    inside = "".join(f"        {line}\n" for line in lines)
    return f"protocols {{\n    static {{\n{inside}    }}\n}}\n"


def _gateway(inside: str) -> str:
    return (
        f"<gateways><gateway_item><name>GW</name>{inside}<defaultgw>1</defaultgw>"
        "</gateway_item></gateways>"
    )


def _opnsense(inside: str) -> str:
    return f"<staticroutes><route>{inside}</route></staticroutes>"


_PLACE = "<the global table or VRF names>"
_UNREAD = f"ip route: <n> route(s) in {_PLACE} whose line is not read, for its destination or its next hop ..."
_UNREAD_XE = f"ip route: <n> route(s) in {_PLACE} whose line is not read ..."
_UNREAD_OS10 = (
    f"ip route: <n> route(s) in {_PLACE} whose line is not read, for its destination, "
    "its next hop or a word after it ..."
)
_ELSEWHERE = "ip route: <n> route(s) whose next hop is in another VRF ..."
_WORDS = "ip route: <n> route(s) with words after the next hop that are not read ..."
_TRACK = "ip route: <n> route(s) with track: ..."
_AOSS = "<line> (a static route in a form this parser does not read; not translated)"
_V4 = "203.0.113.0/24"
_MASKED = "203.0.113.0 255.255.255.0"
_V6 = "2001:db8:5::"
_HOP = "192.0.2.9"
_JUNOS = f"set routing-options static route {_V4}"
_XE_VRF = "vrf definition R\n rd 1:1\n !\n address-family ipv4\n exit-address-family\n!\n"

def _native(family: str, inside: str) -> str:
    return (
        f'<native xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-native"><{family}>'
        f"<route>{inside}</route></{family}></native>"
    )


def _prefixed(document: str) -> str:
    """*document* with its namespace bound to a prefix."""
    return re.sub(r"<(/?)(\w)", r"<\1ios:\2", document).replace("xmlns=", "xmlns:ios=")


def _openconfig(inside: str) -> str:
    return (
        '<network-instances xmlns="http://openconfig.net/yang/network-instance"><network-instance>'
        "<name>default</name><protocols><protocol><identifier>STATIC</identifier><name>DEFAULT</name>"
        f"{inside}</protocol></protocols></network-instance></network-instances>"
    )


def _ietf(family: str, inside: str) -> str:
    return (
        '<routing xmlns="urn:ietf:params:xml:ns:yang:ietf-routing"><control-plane-protocols>'
        "<control-plane-protocol><type>static</type><name>1</name><static-routes>"
        f'<{family} xmlns="urn:ietf:params:xml:ns:yang:ietf-{family}-unicast-routing">{inside}</{family}>'
        "</static-routes></control-plane-protocol></control-plane-protocols></routing>"
    )


_NETCONF = "<path>: static routes, which this parser does not read; not translated"
_NETCONF_V6 = "<path>: static route settings, which this parser does not read; not translated"
_FORWARDING = (
    "<ip-route-interface-forwarding-list><prefix>203.0.113.0</prefix><mask>255.255.255.0</mask>"
    f"<fwd-list><fwd>{_HOP}</fwd></fwd-list></ip-route-interface-forwarding-list>"
)

_JUNOS_NO_HOP = (
    "routing-options static: <n> route(s) with no next hop that is an address (none stated, or a "
    "label-switched path alone, lsp-next-hop <name>) ..."
)

_CASES = [
    # --- IOS-XE over NETCONF
    Case(_NETCONF_V6, "cisco_iosxe", _native("ipv6", f"<a-list><its-key>{_V6}/48</its-key></a-list>"), _V6),
    *(
        Case(_NETCONF, "cisco_iosxe", route, gone)
        for route, gone in (
            (_native("ip", _FORWARDING), "203.0.113."),
            (_native("ip", f"<vrf><name>R</name>{_FORWARDING}</vrf>"), "203.0.113."),
            (_prefixed(_native("ip", _FORWARDING)), "203.0.113."),
            (_openconfig(f"<static-routes><static><prefix>{_V4}</prefix></static></static-routes>"), "203.0.113."),
            (_ietf("ipv4", f"<route><destination-prefix>{_V4}</destination-prefix></route>"), "203.0.113."),
            (_ietf("ipv6", f"<route><destination-prefix>{_V6}/48</destination-prefix></route>"), _V6),
        )
    ),
    # --- RouterOS
    Case("/ip route: <n> route(s) in a routing table other than main ...", "mikrotik_routeros",
         f"/ip route\nadd dst-address={_V4} gateway={_HOP} routing-table=vrf1\n"),
    Case("/ip route: <n> unreachable or prohibit route(s), or blackhole route(s) that name a gateway ...",
         "mikrotik_routeros", f"/ip route\nadd dst-address={_V4} type=unreachable\n"),
    Case("/ip route: <n> line(s) with no destination that are not read as a default route ...",
         "mikrotik_routeros", f"/ip route\nadd action=lookup gateway={_HOP}\n", _HOP),
    Case("/ip route: <n> route(s) with a word that is no key=value and not blackhole ...",
         "mikrotik_routeros", f"/ip route\nadd dst-address={_V4} gateway={_HOP} some-flag\n"),
    *(
        Case("/ip route: <n> route(s) that state no gateway ...", "mikrotik_routeros",
             f"/ip route\nadd dst-address={_V4}{rest}\n")
        for rest in ("", " distance=5", ' gateway=""', " gateway=,")
    ),
    # --- OS10
    *(
        Case(_UNREAD_OS10, "dell_os10", f"{line}\n", gone)
        for line, gone in (
            (f"ip route {_V4}", "203.0.113."),
            (f"ip route {_V4} foo", "203.0.113."),
            (f"ip route 203.0.113.0 {_HOP}", "203.0.113."),
            (f"ip route {_V4} {_HOP} bogus", "203.0.113."),
            (f"ip route {_V4} {_HOP} track 5", "203.0.113."),
            (f"ip route {_V4} {_HOP} bfd", "203.0.113."),
            (f"ipv6 route {_V6}/48", _V6),
            (f"management route {_V4}", "203.0.113."),
            (f"management route {_V6}/48 2001:db8::1", _V6),
        )
    ),
    Case(_UNREAD_OS10, "dell_os10", f"ip route vrf R {_V4}\n", beside="ip vrf R\n!\n"),
    # --- IOS-XE
    *(
        Case(_UNREAD_XE, "cisco_iosxe_cli", f"{line}\n!\n", gone)
        for line, gone in (
            (f"ip route {_MASKED}", "203.0.113."),
            (f"ip route {_V4} {_HOP}", "203.0.113."),
            (f"ip route topology X {_MASKED} {_HOP}", "203.0.113."),
            (f"ipv6 route {_V6}/48", _V6),
            (f"ipv6 route {_V6} 48 2001:db8::1", _V6),
        )
    ),
    Case(_UNREAD_XE, "cisco_iosxe_cli", f"ip route vrf R {_MASKED}\n!\n", beside=_XE_VRF),
    Case(_ELSEWHERE, "cisco_iosxe_cli", f"ip route vrf R {_MASKED} {_HOP} global\n!\n", beside=_XE_VRF),
    Case("ip route: <n> route(s) whose next hop is learned from DHCP ...", "cisco_iosxe_cli",
         f"ip route {_MASKED} GigabitEthernet1/0/1 dhcp\n!\n"),
    # --- NX-OS, EOS and IOS XR
    Case(_UNREAD, "cisco_nxos", f"ip route {_V4}\n"),
    Case(_UNREAD, "arista_eos", f"ip route {_V4}\n!\n"),
    Case(_UNREAD, "cisco_iosxr", _xr(_V4)),
    Case(_ELSEWHERE, "cisco_nxos", f"ip route {_V4} {_HOP} vrf R\n", beside="vrf context R\n"),
    Case(_ELSEWHERE, "arista_eos", f"ip route {_V4} egress-vrf R {_HOP}\n!\n", beside="vrf instance R\n!\n"),
    Case("router static: <n> route(s) whose next hop is in another VRF ...", "cisco_iosxr",
         _xr(f"{_V4} vrf R {_HOP}"), beside="vrf R\n address-family ipv4 unicast\n !\n!\n"),
    Case("ip route: <n> route(s) to a next-hop group: ...", "arista_eos",
         f"ip route {_V4} Nexthop-Group G1\n!\n"),
    Case(_TRACK, "cisco_nxos", f"ip route {_V4} {_HOP} track 5\n", ""),
    Case(_TRACK, "arista_eos", f"ip route {_V4} {_HOP} track bfd\n!\n", ""),
    Case(_TRACK, "cisco_iosxr", _xr(f"{_V4} {_HOP} track T1"), ""),
    Case("ip route: <n> route(s) with label: ...", "arista_eos",
         f"ip route {_V4} {_HOP} label 17\n!\n", ""),
    Case("router static: <n> route(s) with tunnel-id: ...", "cisco_iosxr",
         _xr(f"{_V4} {_HOP} tunnel-id 5"), ""),
    Case("... with vrflabel: ...", "cisco_iosxr", _xr(f"{_V4} {_HOP} vrflabel 5"), ""),
    Case("... with metric: ...", "cisco_iosxr", _xr(f"{_V4} {_HOP} metric 5"), ""),
    Case(_WORDS, "cisco_nxos", f"ip route {_V4} {_HOP} bogus 5\n", ""),
    Case(_WORDS, "arista_eos", f"ip route {_V4} {_HOP} bogus 5\n!\n", ""),
    Case(_WORDS, "cisco_iosxr", _xr(f"{_V4} {_HOP} bogus 5"), ""),
    # --- Junos
    Case("routing-options static: <n> route(s) whose next hop is in another VRF (next-table <table>) ...",
         "juniper_junos", f"{_JUNOS} next-table RED.inet.0\n"),
    Case("routing-options static: <n> reject or receive route(s) ...", "juniper_junos",
         f"{_JUNOS} reject\n"),
    Case("routing-options static: <n> next hop(s) at a preference the tree does not hold ...",
         "juniper_junos", f"{_JUNOS} next-hop {_HOP}\n{_JUNOS} preference 255\n"),
    # One next hop of two: the route is in the output, and the row counts next hops.
    Case("routing-options static: <n> qualified next hop(s) with a metric of their own ...",
         "juniper_junos", f"{_JUNOS} qualified-next-hop 192.0.2.8 metric 5\n", "192.0.2.8",
         beside=f"{_JUNOS} next-hop {_HOP}\n"),
    *(
        Case(_JUNOS_NO_HOP, "juniper_junos", route)
        for route in (
            f"{_JUNOS}\n",
            f"{_JUNOS} tag 7\n{_JUNOS} retain\n",
            f"{_JUNOS} preference 9\n",
            f"{_JUNOS} lsp-next-hop L\n",
            f"{_JUNOS} static-lsp-next-hop L\n",
            f"{_JUNOS} p2mp-lsp-next-hop L\n",
            f"{_JUNOS} spring-te-lsp-next-hop L\n",
            f"set routing-options rib inet.0 static route {_V4} lsp-next-hop L\n",
        )
    ),
    # One next hop of two: the route is in the output without it.
    Case("routing-options static: <n> next hop(s) that are a label-switched path (lsp-next-hop <name>) of a route "
         "with another next hop ...", "juniper_junos", f"{_JUNOS} lsp-next-hop L\n", "",
         beside=f"{_JUNOS} next-hop {_HOP}\n"),
    Case("routing-options rib: <n> static route(s) of a routing table other than inet.0 and inet6.0 ...",
         "juniper_junos", f"set routing-options rib inet.3 static route {_V4} next-hop {_HOP}\n"),
    # --- FortiOS
    Case("router static: <n> route(s) of a VRF other than 0 ...", "fortigate_cli",
         _fortios(f"dst {_MASKED}", f"gateway {_HOP}", 'device "port1"', "vrf 5")),
    Case("router static: <n> blackhole route(s) (set blackhole enable) that name a gateway or a device as well ...",
         "fortigate_cli", _fortios(f"dst {_MASKED}", "blackhole enable", f"gateway {_HOP}")),
    Case("router static: <n> route(s) to an address object or an Internet service ...", "fortigate_cli",
         _fortios('dstaddr "branch"', f"gateway {_HOP}", 'device "port1"'), _HOP),
    Case("router static: <n> route(s) whose gateway is learned from DHCP or PPP ...", "fortigate_cli",
         _fortios(f"dst {_MASKED}", 'device "port1"', "dynamic-gateway enable")),
    Case("router static: <n> route(s) with neither a gateway nor a device ...", "fortigate_cli",
         _fortios(f"dst {_MASKED}", 'sdwan-zone "virtual-wan-link"')),
    Case("router static: <n> route(s) whose destination is not read ...", "fortigate_cli",
         _fortios("dst 203.0.113.0", f"gateway {_HOP}", 'device "port1"')),
    # --- AOS-CX and AOS-S
    Case("ip route: <n> route(s) that discard and answer with an ICMP error (reject) ...", "aruba_aoscx",
         f"ip route {_V4} reject\n"),
    Case("ip route: <n> route(s) that state no next hop ...", "aruba_aoscx",
         f"ip route {_V4} distance 5\n"),
    Case("ip route: <n> route line(s) not read ...", "aruba_aoscx", f"ip route {_MASKED} {_HOP}\n"),
    Case(_AOSS, "aruba_aoss", f"ip route {_MASKED} reject\n"),
    Case(_AOSS, "aruba_aoss", f"ip route {_MASKED} {_HOP} metric 5\n"),
    # --- VyOS
    Case("protocols static: <n> reject route(s) ...", "vyos", _vyos(f"route {_V4} {{", "    reject", "}")),
    Case("protocols static: <n> route(s) through the gateway DHCP gives an interface ...", "vyos",
         _vyos(f"route {_V4} {{", "    dhcp-interface eth1", "}")),
    Case("protocols static: <n> route(s) of a routing table other than the main one ...", "vyos",
         _vyos("table 10 {", f"    route {_V4} {{", f"        next-hop {_HOP} {{", "        }", "    }", "}")),
    Case("protocols static: <n> route(s) through SRv6 segments ...", "vyos",
         _vyos(f"route6 {_V6}/48 {{", "    next-hop 2001:db8::1 {",
               "        segments 2001:db8:aa::1/2001:db8:aa::2", "    }", "}"), _V6),
    Case("protocols static: <n> route(s) whose next hop is in another VRF ...", "vyos",
         _vyos(f"route {_V4} {{", f"    next-hop {_HOP} {{", "        vrf R", "    }", "}")),
    Case("protocols static: <n> route(s) that state no next hop ...", "vyos", _vyos(f"route {_V4} {{", "}")),
    Case("protocols static: <n> route(s) that state no next hop ...", "vyos",
         _vyos(f"route6 {_V6}/48 {{", '    description "x"', "}"), _V6),
    # --- OPNsense
    Case("<staticroutes><route>: a static route through a gateway with no address ...", "opnsense",
         _opnsense(f"<network>{_V4}</network><gateway>GW9</gateway>")),
    Case("<staticroutes><route>: a static route with no <network> or no <gateway> ...", "opnsense",
         _opnsense(f"<network>{_V4}</network>")),
    Case("<gateways><gateway_item>: a default gateway that an interface learns other than by DHCP ...",
         "opnsense", _gateway("<gateway>dynamic</gateway>"), ""),
    Case("<gateways><gateway_item>: a gateway whose <gateway> is not an address ...", "opnsense",
         _gateway("<gateway>fakeName</gateway>"), "fakeName"),
    Case("<gateways><gateway_item>: a gateway that may be the default one ...", "opnsense",
         "<gateways>"
         "<gateway_item><interface>lan</interface><gateway>192.0.2.1</gateway></gateway_item>"
         "<gateway_item><interface>lan</interface><gateway>dynamic</gateway></gateway_item>"
         "</gateways>", ""),
]

#: The entry of the list that is no route in force: a setting, or a
#: route that is not unicast.  Its row holds no job.
_NO_ROUTE = {
    "ip route: <n> line(s) with a setting of static routing or a route that is not unicast ...",
}

#: Where the entries of the document begin.
_ENTRY_RE = re.compile(
    r"/ip route: |ip route: |router static: |routing-options |protocols static: |<staticroutes>|"
    r"<gateways>|<line> \(a static route|<path>: static route|\.\.\. with "
)

#: What stands in an entry for something of the config.
_STANDS_FOR = {
    "<n>": r"\d+", _PLACE: ".+", "<line>": ".+", "<path>": "(?:<[^<>/]+>)+", " ...": ".*", "...": ".*",
}


def _entries(text: str) -> set[str]:
    """The entries of *text* that name a row of static routing."""
    found = (" ".join(match.split()) for match in re.findall(r"\*\*`([^`]+)`\*\*", text))
    return {entry for entry in found if _ENTRY_RE.match(entry)}


def _is_under(row: str, entry: str) -> bool:
    """Whether *row* is one *entry* stands for.  A parser of another
    platform, or of IPv6, says the same under its own head."""
    parts = re.split("(" + "|".join(map(re.escape, _STANDS_FOR)) + ")", entry)
    pattern = "".join(_STANDS_FOR.get(part, re.escape(part)) for part in parts)
    head = re.escape("ip route: ")
    if pattern.startswith(head):
        pattern = "(?:ip route|ipv6 route|router static): " + pattern[len(head):]
    return re.match(pattern, row) is not None


def _ids(case: Case) -> str:
    return f"{case.source}-{' '.join(case.route.split())}"


class TestEveryDocumentedRow:
    def test_each_entry_has_a_config(self) -> None:
        documented = _entries(_CAPABILITIES.read_text(encoding="utf-8"))
        assert documented == {case.entry for case in _CASES} | _NO_ROUTE

    @pytest.mark.parametrize("target", ["arista_eos", "itself"])
    @pytest.mark.parametrize("case", _CASES, ids=_ids)
    def test_its_job_is_partial(self, case: Case, target: str) -> None:
        onto = case.source if target == "itself" else target
        without = _job(case.source, case.beside, onto)
        assert without.status == MigrationJobStatus.completed, without.error
        job = _job(case.source, case.beside + case.route, onto)
        rows = [row for row in job.dropped_tier3_sections if _is_under(row, case.entry)]
        assert len(rows) == 1, job.dropped_tier3_sections
        assert holds_the_job(rows[0])
        assert job.status == MigrationJobStatus.partial
        assert not case.gone or case.gone not in job.rendered
        # The row quotes nothing of a route -- but for AOS-S, whose row is the line.
        assert case.entry == _AOSS or not re.search(r"203\.0\.113\.|192\.0\.2\.|2001:db8:", rows[0])

    @pytest.mark.parametrize(
        ("source", "line"),
        [
            ("cisco_iosxe_cli", "ip route static bfd GigabitEthernet1/0/1 192.0.2.9"),
            ("cisco_iosxe_cli", "ip route profile"),
            ("cisco_iosxe_cli", "ip route-cache"),
            ("cisco_iosxe_cli", "ipv6 route static bfd GigabitEthernet1/0/1 2001:db8::1"),
            ("cisco_iosxe_cli", "ip default-network 10.0.0.0"),
            ("cisco_iosxe_cli", "ip mroute 203.0.113.0 255.255.255.0 192.0.2.9"),
            ("dell_os10", "management route foo"),
        ],
    )
    def test_a_setting_is_no_route(self, source: str, line: str) -> None:
        job = _job(source, f"{line}\n!\n", "arista_eos")
        assert not [row for row in job.dropped_tier3_sections if holds_the_job(row)]
        assert job.status == MigrationJobStatus.completed, job.error

    @pytest.mark.parametrize("inside", [
        _native("ip", ""), _native("ipv6", ""), _native("ip", "<vrf><name>R</name></vrf>"),
        _native("ip", "<ip-route-interface-forwarding-list/>"), _native("ipv6", "<a-list/>"),
        _native("ip", "<ip-route-interface-forwarding-list><prefix/><mask/></ip-route-interface-forwarding-list>"),
        _ietf("ipv4", "<route><destination-prefix> </destination-prefix></route>"),
        _openconfig(""), _openconfig("<static-routes/>"),
        _openconfig("<static-routes><static><prefix/></static></static-routes>"),
        _openconfig(f"<static-routes><state><prefix>{_V4}</prefix></state></static-routes>"),
        _ietf("ipv4", ""), _ietf("ipv6", ""),
    ])
    def test_a_container_with_no_route_holds_nothing(self, inside: str) -> None:
        """A device may answer with the containers alone."""
        job = _job("cisco_iosxe", inside, "arista_eos")
        assert not [row for row in job.dropped_tier3_sections if holds_the_job(row)]
        assert job.status == MigrationJobStatus.completed, job.error

    def test_a_row_for_each_place_and_no_more(self) -> None:
        """The same routes in two models are two places, a document of
        many places has a bounded list, and a deep one a bounded path."""
        both = _native("ip", _FORWARDING * 3) + _openconfig(
            f"<static-routes><static><prefix>{_V4}</prefix></static></static-routes>" * 2,
        )
        rows = [r for r in _job("cisco_iosxe", both, "arista_eos").dropped_tier3_sections if holds_the_job(r)]
        assert [row.partition(":")[0] for row in rows] == [
            "<data><native><ip><route>",
            "<data><network-instances><network-instance><protocols><protocol><static-routes>",
        ]
        many = "".join(
            f"<x{n}><static-routes><prefix>{_V4}</prefix></static-routes></x{n}>" for n in range(30)
        )
        rows = [r for r in _job("cisco_iosxe", many, "arista_eos").dropped_tier3_sections if holds_the_job(r)]
        assert len(rows) == 21 and rows[-1].startswith("(10 more places with static routes")
        deep = "<y>" * 60 + f"<static-routes><prefix>{_V4}</prefix></static-routes>" + "</y>" * 60
        row, = [r for r in _job("cisco_iosxe", deep, "arista_eos").dropped_tier3_sections if holds_the_job(r)]
        assert row.count("<y>") == 15

    @pytest.mark.parametrize(
        ("source", "route", "beside", "where"),
        [
            ("cisco_iosxe_cli", f"ip route vrf R {_MASKED}\n!\n", _XE_VRF, "VRF R"),
            ("dell_os10", f"ip route vrf R {_V4}\n", "ip vrf R\n!\n", "VRF R"),
            ("dell_os10", f"management route {_V4}\n", "", "VRF management"),
            ("cisco_iosxe_cli", f"ip route {_MASKED}\n!\n", "", "the global table"),
        ],
    )
    def test_the_row_says_where_to_look(
        self, source: str, route: str, beside: str, where: str,
    ) -> None:
        rows = [
            row for row in _job(source, beside + route, "arista_eos").dropped_tier3_sections
            if holds_the_job(row)
        ]
        assert len(rows) == 1 and rows[0].startswith(f"ip route: 1 route(s) in {where} whose line")


class TestTheReadingCanFail:
    def test_an_entry_with_no_config_is_seen(self) -> None:
        text = "* **`ip route: <n> route(s) of a\n  new kind ...`** (EOS) -- text"
        assert _entries(text) == {"ip route: <n> route(s) of a new kind ..."}

    def test_a_row_of_another_entry_is_not_taken(self) -> None:
        assert not _is_under("ip route: 2 route(s) with label: it is not kept", _TRACK)
        assert _is_under("router static: 2 route(s) with track: it is not kept", _TRACK)


# ---------------------------------------------------------------------------
# One place marks a row that holds the job
# ---------------------------------------------------------------------------


def _strings_that_mark(source: str) -> list[int]:
    """The lines of *source* with a string that ends a row the way a row
    that holds the job ends, docstrings apart."""
    tree = ast.parse(source)
    documented = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.body and isinstance(node.body[0], ast.Expr)
    }
    # A string under a field of a model is its documentation too.
    documented |= {
        id(node.value) for node in ast.walk(tree)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    }
    return [
        node.lineno for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        and "the job is partial for this" in node.value and id(node) not in documented
    ]


def test_one_place_marks_a_row_that_holds_the_job() -> None:
    package = Path(netcanon.__file__).parent
    found = {
        path.relative_to(package).as_posix(): lines
        for path in sorted(package.rglob("*.py"))
        if (lines := _strings_that_mark(path.read_text(encoding="utf-8")))
    }
    assert list(found) == ["migration/_tier3_detection.py"]
    assert len(found["migration/_tier3_detection.py"]) == 1


def test_a_second_place_is_seen() -> None:
    assert _strings_that_mark(
        '"""the job is partial for this"""\nx = f"{1}: gone; the job is partial for this"\n'
    ) == [2]


# ---------------------------------------------------------------------------
# A renderer that leaves a route out
# ---------------------------------------------------------------------------

#: (source, the routes, how many there are): what one target or another
#: has no form for.
_ROUTES: dict[str, tuple[str, str, int]] = {
    "out of an interface": ("arista_eos", f"ip route {_V4} Ethernet1\n!\n", 1),
    "of a VRF": ("arista_eos", f"vrf instance R\n!\nip route vrf R {_V4} {_HOP}\n!\n", 1),
    "discards": ("arista_eos", f"ip route {_V4} Null0\n!\n", 1),
    "discards beside a next hop": (
        "arista_eos", f"ip route {_V4} {_HOP}\nip route {_V4} Null0 200\n!\n", 2),
    "a backup": ("arista_eos", f"ip route {_V4} {_HOP}\nip route {_V4} 192.0.2.8 200\n!\n", 2),
    "two next hops": ("arista_eos", f"ip route {_V4} {_HOP}\nip route {_V4} 192.0.2.8\n!\n", 2),
    "a next hop with a space": (
        "mikrotik_routeros",
        f'/interface ethernet\nset [ find default-name=ether1 ] name="my port"\n'
        f'/ip route\nadd dst-address={_V4} gateway="my port"\n', 1),
}


def _routes_in(target: str, rendered: str) -> int:
    """How many routes to 203.0.113.0/24 the output of *target* states."""
    return sum(r.destination == _V4 for r in get_codec(target).parse(rendered).static_routes)


@pytest.mark.parametrize("target", PUBLIC)
@pytest.mark.parametrize("shape", _ROUTES)
def test_a_route_a_renderer_leaves_out_holds_the_job(shape: str, target: str) -> None:
    source, routes, stated = _ROUTES[shape]
    assert _routes_in(source, _config(source, routes)) == stated
    job = _job(source, routes, target)
    assert job.rendered
    if _routes_in(target, job.rendered) < stated:
        assert job.status == MigrationJobStatus.partial


@pytest.mark.parametrize("target", ["opnsense", "juniper_junos", "aruba_aoss", "cisco_iosxe"])
def test_the_reading_sees_a_route_left_out(target: str) -> None:
    """A route out of an interface is one these four do not write: the
    test above asked them for the job's status."""
    source, routes, stated = _ROUTES["out of an interface"]
    assert _routes_in(target, _job(source, routes, target).rendered or "") < stated
