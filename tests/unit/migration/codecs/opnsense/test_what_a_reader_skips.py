"""What an OPNsense reader skips inside an element it reads is a row.

Each reader of the OPNsense parser takes some children of the element
it reads -- a zone's ``<if>`` and ``<ipaddr>``, a CARP address's
``<vhid>`` -- and looked at no other.  A zone's ``<blockpriv>``, a
DHCP zone's static leases, a user's ``<authorizedkeys>``, a gateway's
``<interface>`` and its monitoring were in no output and no row, in
jobs that said ``completed``.  And of the virtual IPs only a CARP or
VRRP address was read: an IP alias -- an extra address of its
interface -- was dropped with nothing said, as was a Proxy ARP address
and an authentication server that is not RADIUS.

Now each reader says which children it takes (the parser's ``_*_TAKES``
tables, typed again here), and every other child of an element it
reads is a row by its path, after the rows of what no reader takes and
bounded with them.  An IP alias is an extra address of its interface,
or with a ``<vhid>`` an address of that CARP group; a virtual IP of
another mode, and a server of another type, is a row that names its
mode or type and nothing of what it holds.

The tables are held to the parser two ways, on a document written here
(HAND) whose every child of a table matters: with each child of a table
taken out wherever that table's reader reads, the tree or the reader's
own rows move -- but for the children read as of no effect, each with
its reason -- and with every child the rows name taken out, on HAND and
on every committed input, the tree is what it was.  The checks are
handed a table that leaves a child out, one that takes a child nothing
reads, and the parser with the rows taken out, and have to fail.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from xml.etree import ElementTree as ET

import pytest
from defusedxml import ElementTree as DET

from netcanon.migration._tier3_detection import LEFT_OUT_ROWS_SHOWN, holds_the_job
from netcanon.migration.codecs.opnsense import parse as pp
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_vlan_members_reach_the_output import CAPTURES

pytestmark = pytest.mark.unit

OPNSENSE_CAPTURES = [path for codec, _, path in CAPTURES if codec == "opnsense"]

#: The children each reader takes, typed from the readers.
TAKES: dict[str, frozenset[str]] = {
    "_ZONE_TAKES": frozenset({
        "if", "descr", "enable", "mtu", "ipaddr", "subnet", "ipaddrv6", "subnetv6",
    }),
    "_VIP_TAKES": frozenset({
        "mode", "vhid", "subnet", "subnet_bits", "type", "advskew", "advbase",
        "password", "descr", "interface",
    }),
    "_VLAN_TAKES": frozenset({"if", "tag", "vlanif", "descr", "proto", "pcp"}),
    "_DHCP_ZONE_TAKES": frozenset({
        "enable", "range", "gateway", "dnsserver", "domain", "defaultleasetime",
        "maxleasetime",
    }),
    "_LAGG_TAKES": frozenset({"laggif", "members", "proto"}),
    "_SNMPD_TAKES": frozenset({
        "enable", "rocommunity", "syslocation", "syscontact", "traphost",
    }),
    "_NETSNMP_TAKES": frozenset({"general"}),
    "_NETSNMP_GENERAL_TAKES": frozenset({
        "enabled", "community", "syslocation", "syscontact",
    }),
    "_USER_TAKES": frozenset({
        "name", "password", "groupname", "scope", "priv", "disabled", "expires",
    }),
    "_RADIUS_TAKES": frozenset({
        "type", "host", "radius_secret", "radius_auth_port", "radius_acct_port",
    }),
    "_GATEWAY_TAKES": frozenset({"name", "gateway", "disabled", "defaultgw", "force_down"}),
    "_DYNAMIC_DEFAULT_TAKES": frozenset({
        "name", "gateway", "disabled", "defaultgw", "force_down", "interface", "ipprotocol",
    }),
    "_UNMARKED_TAKES": frozenset({
        "name", "gateway", "disabled", "defaultgw", "force_down", "interface", "ipprotocol",
        "priority",
    }),
    "_ROUTE_TAKES": frozenset({"network", "gateway", "disabled", "descr"}),
    "_VIRTUALIP_TAKES": frozenset({"vip"}),
    "_VLANS_TAKES": frozenset({"vlan"}),
    "_LAGGS_TAKES": frozenset({"lagg"}),
    "_GATEWAYS_TAKES": frozenset({"gateway_item"}),
    "_STATICROUTES_TAKES": frozenset({"route"}),
}

#: Where each table's reader reads: a path of tags from the top, ``*``
#: for any zone.
PLACES: dict[tuple[str, ...], str] = {
    ("interfaces", "*"): "_ZONE_TAKES",
    ("dhcpd", "*"): "_DHCP_ZONE_TAKES",
    ("virtualip", "vip"): "_VIP_TAKES",
    ("vlans", "vlan"): "_VLAN_TAKES",
    ("laggs", "lagg"): "_LAGG_TAKES",
    ("snmpd",): "_SNMPD_TAKES",
    ("OPNsense", "netsnmp"): "_NETSNMP_TAKES",
    ("OPNsense", "netsnmp", "general"): "_NETSNMP_GENERAL_TAKES",
    ("system", "user"): "_USER_TAKES",
    ("system", "authserver"): "_RADIUS_TAKES",
    ("virtualip",): "_VIRTUALIP_TAKES",
    ("vlans",): "_VLANS_TAKES",
    ("laggs",): "_LAGGS_TAKES",
}

#: The children of a table that are read and change nothing the tree
#: holds, each with why.
NO_EFFECT: dict[tuple[str, str], str] = {
    ("_VIP_TAKES", "type"): (
        "tells a NAT rule a single address from a network; the address is "
        "written the same either way"
    ),
    ("_DYNAMIC_DEFAULT_TAKES", "name"): (
        "a route through a gateway with no address is not translated, "
        "whatever the gateway is called"
    ),
    ("_DYNAMIC_DEFAULT_TAKES", "gateway"): "a gateway that states no address is a dynamic one too",
    ("_DYNAMIC_DEFAULT_TAKES", "force_down"): "an item that states 0 is not down, as one that states none",
    ("_UNMARKED_TAKES", "force_down"): "an item that states 0 is not down, as one that states none",
    ("_UNMARKED_TAKES", "defaultgw"): "an item that states 0 is not marked, nor is one that states none",
}

_A_TAG = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}")
_A_SHOWN_TAG = r"(?:[A-Za-z_][A-Za-z0-9_.-]{0,63}|\?)"
_AN_ELEMENT_ROW = re.compile(rf"\A(?:<{_A_SHOWN_TAG}>)*<{_A_SHOWN_TAG}/?>\Z")
_A_MORE_ROW = re.compile(r"\A\([1-9][0-9]* more elements not read; not listed\)\Z")

HAND = "\n".join((
    "<opnsense>",
    "  <system>",
    "    <hostname>fw1</hostname>",
    "    <user><name>fakeAdmin</name><password>$2y$10$fakeHashValue</password>"
    "<groupname>admins</groupname><scope>user</scope><descr>fakeUserDescr</descr>"
    "<uid>2000</uid><expires>01/01/2000</expires><disabled>0</disabled></user>",
    "    <user><name>fakeLocked</name><disabled>1</disabled>"
    "<descr>fakeLockedDescr</descr></user>",
    "    <user><name>fakeRoot</name><scope>system</scope></user>",
    "    <user><name>fakeApi</name><scope>user</scope><priv>page-all</priv></user>",
    "    <user/>",
    "    <authserver><type>radius</type><host>192.0.2.10</host>"
    "<radius_secret>fakeRadiusSecret</radius_secret>"
    "<radius_auth_port>1645</radius_auth_port><radius_acct_port>1646</radius_acct_port>"
    "<refid>fakeRefid</refid><radius_timeout>5</radius_timeout></authserver>",
    "    <authserver><type>ldap</type><host>192.0.2.20</host>"
    "<ldap_bindpw>fakeLdapSecret</ldap_bindpw></authserver>",
    "  </system>",
    "  <interfaces>",
    "    <lan><if>igb1</if><descr>fakeLan</descr><enable>1</enable><mtu>9000</mtu>"
    "<ipaddr>192.0.2.1</ipaddr><subnet>24</subnet><ipaddrv6>2001:db8::1</ipaddrv6>"
    "<subnetv6>64</subnetv6><blockpriv>1</blockpriv><media/></lan>",
    "    <wan><if>igb0</if><enable>1</enable><ipaddr>dhcp</ipaddr><spoofmac/></wan>",
    "  </interfaces>",
    "  <virtualip>",
    "    <vip><mode>carp</mode><interface>lan</interface><vhid>7</vhid>"
    "<subnet>192.0.2.254</subnet><subnet_bits>24</subnet_bits><type>single</type>"
    "<advskew>100</advskew><advbase>2</advbase><password>fakeCarpPass</password>"
    "<descr>fakeCarp</descr><noexpand/></vip>",
    "    <vip><mode>ipalias</mode><interface>lan</interface><subnet>192.0.2.9</subnet>"
    "<subnet_bits>24</subnet_bits><descr>fakeAliasDescr</descr></vip>",
    "    <vip><mode>ipalias</mode><interface>lan</interface><vhid>7</vhid>"
    "<subnet>192.0.2.253</subnet><subnet_bits>32</subnet_bits></vip>",
    "    <vip><mode>proxyarp</mode><interface>lan</interface>"
    "<subnet>198.51.100.5</subnet><subnet_bits>32</subnet_bits></vip>",
    "    <vip/>",
    "  </virtualip>",
    "  <vlans>",
    "    <vlan><if>igb1</if><tag>10</tag><vlanif>vlan0.10</vlanif><descr>fakeVlan</descr>"
    "<pcp>3</pcp><proto>802.1q</proto></vlan>",
    "    <vlan><if>igb2</if><tag>20</tag><vlanif>vlan0.20</vlanif><proto>802.1ad</proto></vlan>",
    "  </vlans>",
    "  <dhcpd>",
    "    <lan><enable/><range><from>192.0.2.100</from><to>192.0.2.200</to></range>"
    "<gateway>192.0.2.1</gateway><dnsserver>192.0.2.53</dnsserver>"
    "<dnsserver>198.51.100.53</dnsserver><domain>example.test</domain>"
    "<defaultleasetime>604800</defaultleasetime><maxleasetime>604800</maxleasetime>"
    "<staticmap><mac>00:00:5e:00:53:01</mac><ipaddr>192.0.2.150</ipaddr></staticmap></lan>",
    "    <opt1><range><from>198.51.100.100</from><to>198.51.100.200</to></range>"
    "<staticmap><ipaddr>198.51.100.150</ipaddr></staticmap></opt1>",
    "  </dhcpd>",
    "  <laggs><lagg><members>igb3,igb4</members><laggif>lagg0</laggif>"
    "<proto>failover</proto><descr>fakeLagg</descr></lagg></laggs>",
    "  <snmpd><enable/><rocommunity>fakeCommunity</rocommunity><syslocation>fakeRoom</syslocation>"
    "<syscontact>fakeContact</syscontact><traphost>192.0.2.162</traphost>"
    "<pollport>161</pollport></snmpd>",
    "  <gateways>",
    "    <gateway_item><name>GW</name><gateway>192.0.2.254</gateway>"
    "<defaultgw>1</defaultgw><interface>lan</interface><weight>1</weight></gateway_item>",
    "    <gateway_item><name>GW2</name><gateway>192.0.2.252</gateway>"
    "<defaultgw>1</defaultgw><force_down>1</force_down></gateway_item>",
    "    <gateway_item><name>GW3</name><gateway>192.0.2.251</gateway>"
    "<disabled>1</disabled></gateway_item>",
    "  </gateways>",
    "  <staticroutes>",
    "    <route><network>203.0.113.0/24</network><gateway>GW2</gateway>"
    "<descr>fakeRoute</descr></route>",
    "    <route><network>198.51.100.0/24</network><gateway>GW3</gateway></route>",
    "    <route><network>192.0.2.128/25</network><gateway>192.0.2.250</gateway>"
    "<disabled>1</disabled></route>",
    "  </staticroutes>",
    "</opnsense>",
    "",
))

#: The SNMP settings of OPNsense 19.1 and later.  In force, they are
#: read and those of ``<snmpd>`` are not, so the two are not in one
#: document here.
PLUGIN = "\n".join((
    "<opnsense>",
    "  <system><hostname>fw1</hostname></system>",
    "  <OPNsense><netsnmp><general><enabled>1</enabled><community>fakeCommunity</community>"
    "<syslocation>fakeRoom</syslocation><syscontact>fakeContact</syscontact>"
    "<l3visibility>1</l3visibility></general>"
    "<user><users><user><username>fakeV3</username></user></users></user></netsnmp></OPNsense>",
    "</opnsense>",
    "",
))

#: PLUGIN's rows.
PLUGIN_ROWS = ["<OPNsense><netsnmp><user>", "<OPNsense><netsnmp><general><l3visibility>"]

#: Default gateways an interface learns: by DHCP, by DHCPv6 on an
#: interface with an IPv4 address of its own, one that is off, and one no
#: client of the config learns, at a path of its own, since one path has
#: one row.
DYNAMIC = (
    "<opnsense><interfaces><wan><if>igb0</if><enable>1</enable><ipaddr>dhcp</ipaddr></wan>"
    "<opt1><if>igb1</if><enable>1</enable><ipaddr>192.0.2.1</ipaddr><subnet>24</subnet>"
    "<ipaddrv6>dhcp6</ipaddrv6></opt1></interfaces><gateways>"
    "<gateway_item><name>A</name><gateway>dynamic</gateway><defaultgw>1</defaultgw>"
    "<force_down>0</force_down>"
    "<interface>wan</interface><ipprotocol>inet</ipprotocol></gateway_item>"
    "<gateway_item><name>B</name><gateway>dynamic</gateway><defaultgw>1</defaultgw>"
    "<interface>opt1</interface><ipprotocol>inet6</ipprotocol></gateway_item>"
    "<gateway_item><name>C</name><gateway>dynamic</gateway><defaultgw>1</defaultgw>"
    "<interface>opt9</interface><disabled>1</disabled></gateway_item>"
    "</gateways><OPNsense><Gateways>"
    "<gateway_item><name>D</name><gateway>dynamic</gateway><defaultgw>1</defaultgw>"
    "<interface>opt9</interface></gateway_item>"
    "</Gateways></OPNsense></opnsense>"
)

#: A document with gateways of which none is marked: two with an address,
#: the priority says which is the default; one that is off, and ahead of
#: both; and one an interface learns for IPv6, other than by DHCP.  A
#: static route goes through one of them by its name.
UNMARKED = (
    "<opnsense><interfaces><wan><if>igb0</if><enable>1</enable><ipaddr>192.0.2.5</ipaddr>"
    "<subnet>24</subnet></wan><opt1><if>igb1</if><enable>1</enable>"
    "<ipaddr>198.51.100.1</ipaddr><subnet>24</subnet></opt1></interfaces><gateways>"
    "<gateway_item><name>A</name><gateway>192.0.2.1</gateway><defaultgw>0</defaultgw>"
    "<force_down>0</force_down>"
    "<interface>wan</interface><priority>20</priority></gateway_item>"
    "<gateway_item><name>B</name><gateway>198.51.100.9</gateway>"
    "<interface>opt1</interface><priority>30</priority></gateway_item>"
    "<gateway_item><name>C</name><gateway>198.51.100.7</gateway><disabled>1</disabled>"
    "<interface>opt1</interface><priority>10</priority></gateway_item>"
    "<gateway_item><name>D</name><gateway>dynamic</gateway><ipprotocol>inet6</ipprotocol>"
    "<interface>opt1</interface></gateway_item></gateways>"
    "<staticroutes><route><network>203.0.113.0/24</network><gateway>B</gateway></route>"
    "</staticroutes></opnsense>"
)

#: The document each table's children are taken out of: HAND, but for
#: the plugin's two, the dynamic gateway's and that of a config that
#: marks none.
DOCUMENTS = {
    "_NETSNMP_TAKES": PLUGIN, "_NETSNMP_GENERAL_TAKES": PLUGIN, "_DYNAMIC_DEFAULT_TAKES": DYNAMIC,
    "_UNMARKED_TAKES": UNMARKED,
}

#: HAND's rows, worked out by hand: the readers' own, in the order they
#: read; then what is turned off, in the same order; then each child a
#: reader skips, in the order the readers read their elements.  The
#: ``<vip/>`` and ``<user/>`` of a template state nothing, and have
#: none; nor has a child of an element that is turned off, which its
#: own row stands for -- but an account's, which is in the tree as one
#: that is disabled: what of it is not carried is a row of its own.
HAND_ROWS = [
    "<system><authserver>: a server of type ldap, not translated",
    "<system><user>: an account with a date in <expires>, carried with no expiry "
    "-- OPNsense locks it a day after that date, which may already be past",
    "<virtualip><vip>: a Proxy ARP address, which the firewall answers ARP for "
    "and no interface holds, not translated",
    "<virtualip><vip>: the <descr> of an IP alias, which no address holds, not translated",
    "<vlans><vlan> vlan0.10: <pcp> other than 0 -- the priority its frames are "
    "sent with is not translated",
    "<vlans><vlan> vlan0.20: an 802.1ad (QinQ) tag -- not one 802.1Q tag, so the "
    "VLAN device is not translated",
    "<staticroutes><route>: a static route through a gateway with no address (a "
    "dynamic one, a disabled one, or one this config does not have), not translated"
    "; the job is partial for this",
    "disabled: dhcpd opt1 (the source's DHCP server is not enabled, so it serves "
    "nothing; not translated)",
    "disabled: staticroutes route (a route the source holds disabled, so it "
    "installs nothing; not translated)",
    "disabled: gateways gateway_item (a gateway the source holds disabled, so no "
    "route goes through it; not translated)",
    "disabled: system user descr (part of an account the source holds disabled; "
    "not translated)",
    "<system><authserver><refid>",
    "<system><authserver><radius_timeout>",
    "<system><user><descr>",
    "<system><user><uid>",
    "<interfaces><lan><blockpriv>",
    "<interfaces><lan><media/>",
    "<interfaces><wan><spoofmac/>",
    "<virtualip><vip><noexpand/>",
    "<dhcpd><lan><staticmap>",
    "<laggs><lagg><descr>",
    "<snmpd><pollport>",
    "<gateways><gateway_item><interface>",
    "<gateways><gateway_item><weight>",
]


def _the_document(text: str) -> str:
    """*text* from its ``<opnsense`` to its last ``</opnsense>``."""
    start = text.index("<opnsense")
    end = text.rindex("</opnsense>") + len("</opnsense>")
    return text[start:end]


def _shown(tag: object) -> str:
    return tag if isinstance(tag, str) and _A_TAG.fullmatch(tag) else "?"


def _steps(row: str) -> tuple[str, ...]:
    return tuple(re.findall(r"<([^<>/]+)/?>", row))


def _is_a_dynamic_default(gateway: ET.Element) -> bool:
    return gateway.findtext("gateway") == "dynamic" and gateway.findtext("defaultgw") == "1"


def _is_of_the_unmarked(gateway: ET.Element) -> bool:
    """Whether it is an item of UNMARKED, whose names are its own."""
    return gateway.findtext("name") in ("A", "B", "C", "D") and gateway.findtext("defaultgw") != "1"


def _table_of(path: tuple[str, ...], element: ET.Element | None = None) -> str | None:
    """The table of the reader that reads the element at *path*, by the
    lists typed here: the route reader's wherever they are, in any letter
    case, and the others at their places.  Which of the two for a gateway
    is told by *element*."""
    low = tuple(step.lower() for step in path)
    if low[-1:] == ("gateway_item",):
        dynamic = element is not None and _is_a_dynamic_default(element)
        if element is not None and _is_of_the_unmarked(element):
            return "_UNMARKED_TAKES"
        return "_DYNAMIC_DEFAULT_TAKES" if dynamic else "_GATEWAY_TAKES"
    if low[-2:] == ("staticroutes", "route"):
        return "_ROUTE_TAKES"
    if low[-1:] == ("gateways",):
        return "_GATEWAYS_TAKES"
    if low[-1:] == ("staticroutes",):
        return "_STATICROUTES_TAKES"
    for place, table in PLACES.items():
        if len(place) == len(path) and all(want in ("*", step) for want, step in zip(place, path)):
            return table
    return None


def _without(
    text: str, gone: Callable[[tuple[str, ...], ET.Element, ET.Element], bool],
) -> tuple[str, str]:
    """*text*'s document written again, whole and with each child that
    *gone* names (given its parent's path, its parent and the child) taken
    out, wherever it is."""
    def rewrite(cut: bool) -> str:
        root = DET.fromstring(_the_document(text))
        stack: list[tuple[tuple[str, ...], ET.Element]] = [((), root)]
        while stack:
            path, element = stack.pop()
            for child in list(element):
                if cut and path and gone(path, element, child):
                    element.remove(child)
                    continue
                stack.append(((*path, _shown(child.tag)), child))
        return ET.tostring(root, encoding="unicode")

    return rewrite(False), rewrite(True)


def _rows(text: str) -> list[str]:
    return get_codec("opnsense").parse(text).dropped_tier3_sections


def _tree(text: str) -> dict:
    """What the parser makes of *text*, but its rows."""
    return get_codec("opnsense").parse(text).model_dump(exclude={"dropped_tier3_sections"})


def _outcome(text: str) -> tuple[dict, list[str]]:
    """The tree, and the rows that are not a path: what the readers
    say themselves."""
    rows = _rows(text)
    return _tree(text), [
        row for row in rows if not (_AN_ELEMENT_ROW.match(row) or _A_MORE_ROW.match(row))
    ]


def _skipped(rows: list[str]) -> list[str]:
    """The rows that name a child of an element a reader reads."""
    return [
        row for row in rows
        if _AN_ELEMENT_ROW.match(row) and _table_of(_steps(row)[:-1]) is not None
    ]


def _of_a_locked_account(row: str) -> bool:
    """Whether *row* names a child of an account that is disabled: the
    same path as an open account's, in a row of another kind."""
    return row.startswith("disabled: system user ") and "(part of an account" in row


def _check_the_rows_name_nothing_read(text: str) -> list[str]:
    """With every child the rows name taken out wherever its path is,
    the tree is what it was and so are the other rows: no reader took
    it.  Returns those rows."""
    rows = _rows(text)
    skipped = _skipped(rows)
    named = {_steps(row) for row in skipped}
    whole, cut = _without(
        text,
        # A path the row of one gateway names is read in another.
        lambda path, element, child: (*path, _shown(child.tag)) in named
        and not (_is_a_dynamic_default(element) and child.tag in TAKES["_DYNAMIC_DEFAULT_TAKES"]),
    )
    assert (cut != whole) == bool(skipped)
    assert _tree(cut) == _tree(whole)
    assert [row for row in _rows(cut) if not _of_a_locked_account(row)] == [
        row for row in _rows(whole) if row not in skipped and not _of_a_locked_account(row)
    ]
    return skipped


def _check_the_child_moves(table: str, tag: str) -> None:
    """With *tag* taken out of every element *table*'s reader reads in
    the table's document, the tree or the readers' own rows move."""
    whole, cut = _without(
        DOCUMENTS.get(table, HAND),
        lambda path, element, child: _table_of(path, element) == table and child.tag == tag,
    )
    assert cut != whole, (table, tag)
    assert _outcome(cut) != _outcome(whole), (table, tag)


# ---------------------------------------------------------------------------
# The tables are the parser's
# ---------------------------------------------------------------------------


def test_the_parsers_tables_are_the_typed_ones() -> None:
    """Each table of the parser is the one typed here, and the parser has
    no other."""
    assert {name for name in vars(pp) if name.startswith("_") and name.endswith("_TAKES")} == set(
        TAKES
    )
    for name, takes in TAKES.items():
        assert getattr(pp, name) == takes, name


@pytest.mark.parametrize(
    ("table", "tag"),
    sorted((table, tag) for table, tags in TAKES.items() for tag in tags),
    ids=lambda value: value,
)
def test_each_child_a_reader_takes_moves_the_tree(table: str, tag: str) -> None:
    """Taken out wherever its reader reads, a child of a table moves the
    tree, or a row the reader writes -- but for those read as of no
    effect."""
    if (table, tag) in NO_EFFECT:
        whole, cut = _without(
            DOCUMENTS.get(table, HAND),
            lambda path, element, child: _table_of(path, element) == table and child.tag == tag,
        )
        assert cut != whole
        assert _outcome(cut) == _outcome(whole), NO_EFFECT[(table, tag)]
        return
    _check_the_child_moves(table, tag)


# ---------------------------------------------------------------------------
# The rows
# ---------------------------------------------------------------------------


def test_hand_gives_its_rows() -> None:
    """HAND's rows are the ones worked out by hand, and PLUGIN's."""
    assert _rows(HAND) == HAND_ROWS
    assert _rows(PLUGIN) == PLUGIN_ROWS


def test_a_row_shows_no_value() -> None:
    """A row names a mode, a type or a path, and nothing an element holds."""
    for row in _rows(HAND):
        for value in ("fake", "192.0.2.", "198.51.100.", "203.0.113.", "2001:db8", "00:00:5e",
                      "$2y$", "1645", "GW2", "GW3", "example.test", "01/01/2000", "2000"):
            assert value not in row, (value, row)


@pytest.mark.parametrize(
    "text", [HAND, PLUGIN, *OPNSENSE_CAPTURES],
    ids=["HAND", "PLUGIN", *(f"committed-{n}" for n in range(len(OPNSENSE_CAPTURES)))],
)
def test_what_the_rows_name_is_not_read(text: object) -> None:
    """With every child the rows name taken out, the tree is what it
    was: no reader took it."""
    raw = text if isinstance(text, str) else text.read_text(encoding="utf-8")
    _check_the_rows_name_nothing_read(raw)


def test_the_committed_inputs_have_such_rows() -> None:
    """The committed inputs hold children the readers skip: the check
    above is not run on nothing."""
    assert OPNSENSE_CAPTURES
    found = [
        row for path in OPNSENSE_CAPTURES
        for row in _skipped(_rows(path.read_text(encoding="utf-8")))
    ]
    assert found


def test_the_rows_are_bounded() -> None:
    """Past ``LEFT_OUT_ROWS_SHOWN`` paths one row counts the rest."""
    children = "".join(f"<setting{n}>1</setting{n}>" for n in range(LEFT_OUT_ROWS_SHOWN + 50))
    text = f"<opnsense><interfaces><lan><if>igb1</if>{children}</lan></interfaces></opnsense>"
    rows = _rows(text)
    assert len(rows) == LEFT_OUT_ROWS_SHOWN + 1
    assert rows[0] == "<interfaces><lan><setting0>"
    assert rows[-1] == "(50 more elements not read; not listed)"


def test_a_child_written_twice_is_one_row() -> None:
    """Two children of one path, in one element or two, are one row,
    which holds something where either does."""
    text = (
        "<opnsense><system><user><name>a</name><apikeys/></user>"
        "<user><name>b</name><apikeys><item>1</item></apikeys><apikeys/></user>"
        "</system></opnsense>"
    )
    assert _rows(text) == ["<system><user><apikeys>"]


def test_an_element_of_a_template_states_nothing() -> None:
    """An empty ``<vip/>``, ``<lagg/>``, ``<vlan/>``, ``<user/>``,
    ``<authserver/>``, ``<route/>`` or ``<gateway_item/>`` -- as a
    template writes them -- is no row and nothing in the tree."""
    text = (
        "<opnsense><system><user/><authserver/></system><virtualip><vip/></virtualip>"
        "<vlans><vlan/></vlans><laggs><lagg/></laggs><gateways><gateway_item/></gateways>"
        "<staticroutes><route/></staticroutes></opnsense>"
    )
    tree = get_codec("opnsense").parse(text)
    assert tree.dropped_tier3_sections == []
    assert not (tree.local_users or tree.radius_servers or tree.vlans or tree.lags
                or tree.static_routes or tree.interfaces)


# ---------------------------------------------------------------------------
# The virtual IPs
# ---------------------------------------------------------------------------


def _lan(vips: str, interfaces: str = "") -> str:
    return (
        "<opnsense><interfaces><lan><if>igb1</if><ipaddr>192.0.2.1</ipaddr>"
        "<subnet>24</subnet><ipaddrv6>2001:db8::1</ipaddrv6><subnetv6>64</subnetv6></lan>"
        f"{interfaces}</interfaces><virtualip>{vips}</virtualip></opnsense>"
    )


def _alias(subnet: str, bits: str = "24", *, vhid: str = "", zone: str = "lan") -> str:
    return (
        f"<vip><mode>ipalias</mode><interface>{zone}</interface><subnet>{subnet}</subnet>"
        f"<subnet_bits>{bits}</subnet_bits>" + (f"<vhid>{vhid}</vhid>" if vhid else "") + "</vip>"
    )


_CARP = (
    "<vip><mode>carp</mode><interface>lan</interface><vhid>7</vhid>"
    "<subnet>192.0.2.254</subnet><subnet_bits>24</subnet_bits></vip>"
)


def test_an_ip_alias_is_an_extra_address_of_its_interface() -> None:
    """An IP alias with no VHID is a secondary address of its zone's
    interface, of the ``<subnet_bits>`` prefix; an IPv6 one too, link-local
    where the address is."""
    tree = get_codec("opnsense").parse(_lan(
        _alias("192.0.2.9") + _alias("2001:db8::9", "64") + _alias("fe80::9", "64"),
    ))
    lan = next(iface for iface in tree.interfaces if iface.name == "igb1")
    assert [(a.ip, a.prefix_length, a.is_secondary) for a in lan.ipv4_addresses] == [
        ("192.0.2.1", 24, False), ("192.0.2.9", 24, True),
    ]
    assert [(a.ip, a.prefix_length, a.is_secondary, a.scope) for a in lan.ipv6_addresses] == [
        ("2001:db8::1", 64, False, "global"),
        ("2001:db8::9", 64, True, "global"),
        ("fe80::9", 64, True, "link-local"),
    ]
    assert tree.dropped_tier3_sections == []


def test_an_ip_alias_of_a_vhid_is_an_address_of_that_group() -> None:
    """With a ``<vhid>`` an alias is an address of its interface's group
    of that VHID, which may come after it."""
    tree = get_codec("opnsense").parse(_lan(_alias("192.0.2.253", "32", vhid="7") + _CARP))
    lan = next(iface for iface in tree.interfaces if iface.name == "igb1")
    assert [group.virtual_ips for group in lan.vrrp_groups] == [["192.0.2.254", "192.0.2.253"]]
    assert [a.ip for a in lan.ipv4_addresses] == ["192.0.2.1"]
    assert tree.dropped_tier3_sections == []


def test_an_address_is_carried_once() -> None:
    """An alias of an address the interface or the group already has
    adds nothing, written however it is."""
    tree = get_codec("opnsense").parse(_lan(
        _CARP + _alias("192.0.2.1") + _alias("192.0.2.9") + _alias("192.0.2.9")
        + _alias("2001:db8:0::1", "64") + _alias("192.0.2.254", "32", vhid="7"),
    ))
    lan = next(iface for iface in tree.interfaces if iface.name == "igb1")
    assert [a.ip for a in lan.ipv4_addresses] == ["192.0.2.1", "192.0.2.9"]
    assert [a.ip for a in lan.ipv6_addresses] == ["2001:db8::1"]
    assert [group.virtual_ips for group in lan.vrrp_groups] == [["192.0.2.254"]]


@pytest.mark.parametrize(
    ("vip", "row"),
    [
        (_alias("192.0.2.9", vhid="8"),
         "<virtualip><vip>: an IP alias of a VHID that its interface has no CARP or "
         "VRRP group of, not translated"),
        (_alias("192.0.2.9", vhid="x"),
         "<virtualip><vip>: an IP alias of a VHID that its interface has no CARP or "
         "VRRP group of, not translated"),
        (_alias("192.0.2.9", "33"),
         "<virtualip><vip>: an IP alias with no prefix length from 0 to 32 in "
         "<subnet_bits>, not translated"),
        (_alias("2001:db8::9", "129"),
         "<virtualip><vip>: an IP alias with no prefix length from 0 to 128 in "
         "<subnet_bits>, not translated"),
        (_alias("192.0.2.9", "99999999999999999999"),
         "<virtualip><vip>: an IP alias with no prefix length from 0 to 32 in "
         "<subnet_bits>, not translated"),
        (_alias("192.0.2.300"),
         "<virtualip><vip>: an IP alias whose <subnet> is not an address, not translated"),
        (_alias("192.0.2.9", zone="wan"),
         "<virtualip><vip>: an IP alias on an interface with no static IPv4 address, "
         "not translated"),
        (_alias("192.0.2.9", zone="opt9"),
         "<virtualip><vip>: on a zone that <interfaces> does not have, not translated"),
        ("<vip><mode>proxyarp</mode><interface>lan</interface><subnet>198.51.100.5</subnet></vip>",
         "<virtualip><vip>: a Proxy ARP address, which the firewall answers ARP for "
         "and no interface holds, not translated"),
        ("<vip><mode>other</mode><interface>lan</interface><subnet>198.51.100.5</subnet></vip>",
         "<virtualip><vip>: an address of type Other, which the firewall routes and "
         "no interface holds, not translated"),
        ("<vip><mode>fakeMode</mode><interface>lan</interface></vip>",
         "<virtualip><vip>: a virtual IP of a mode this parser does not read, not translated"),
        ("<vip><interface>lan</interface><subnet>198.51.100.5</subnet></vip>",
         "<virtualip><vip>: a virtual IP with no <mode>, not translated"),
        ("<vip><mode>carp</mode><interface>lan</interface><vhid>256</vhid>"
         "<subnet>198.51.100.5</subnet></vip>",
         "<virtualip><vip>: a CARP or VRRP address with no VHID from 1 to 255, not translated"),
    ],
)
def test_a_virtual_ip_not_carried_is_said(vip: str, row: str) -> None:
    """A virtual IP that is not carried is a row that says why, and the
    tree is as it is without it."""
    wan = "<wan><if>igb0</if><ipaddr>dhcp</ipaddr></wan>"
    text = _lan(vip, wan)
    assert _rows(text) == [row]
    assert _tree(text) == _tree(_lan("", wan))


def test_a_job_writes_an_alias_as_an_address() -> None:
    """Onto IOS-XE an alias is a ``secondary`` address of its interface,
    and onto Junos an address of its unit, read from the output text."""
    text = _lan(_alias("192.0.2.9"))
    iosxe = run_plan_with_checked_names(
        get_codec("opnsense"), get_codec("cisco_iosxe_cli"), text, port_rename_map={},
    )
    assert iosxe.rendered, iosxe.error
    assert "ip address 192.0.2.9 255.255.255.0 secondary" in iosxe.rendered
    junos = run_plan_with_checked_names(
        get_codec("opnsense"), get_codec("juniper_junos"), text, port_rename_map={},
    )
    assert junos.rendered, junos.error
    assert "address 192.0.2.9/24" in junos.rendered


# ---------------------------------------------------------------------------
# The other readers' rows
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "row"),
    [
        ("ldap", "<system><authserver>: a server of type ldap, not translated"),
        ("LDAP-TOTP", "<system><authserver>: a server of type ldap-totp, not translated"),
        ("totp", "<system><authserver>: a server of type totp, not translated"),
        ("voucher", "<system><authserver>: a server of type voucher, not translated"),
        ("local", "<system><authserver>: a server of type local, not translated"),
        ("fakeKind", "<system><authserver>: a server of a type this parser does not read, "
                     "not translated"),
        ("", "<system><authserver>: a server with no <type>, not translated"),
    ],
)
def test_a_server_that_is_not_radius_names_its_type_only(kind: str, row: str) -> None:
    """A server of another type is a row naming its type, never its host
    or what it holds."""
    text = (
        f"<opnsense><system><authserver><type>{kind}</type><host>192.0.2.20</host>"
        "<ldap_bindpw>fakeLdapSecret</ldap_bindpw><name>fakeServerName</name>"
        "</authserver></system></opnsense>"
    )
    tree = get_codec("opnsense").parse(text)
    assert tree.dropped_tier3_sections == [row]
    assert tree.radius_servers == []


@pytest.mark.parametrize(
    ("body", "row"),
    [
        ("<system><authserver><type>radius</type><radius_secret>fakeSecret</radius_secret>"
         "</authserver></system>",
         "<system><authserver>: a RADIUS server with no <host>, not translated"),
        ("<system><user><descr>fakeUser</descr></user></system>",
         "<system><user>: an account with no <name>, not translated"),
        ("<vlans><vlan><if>igb1</if><vlanif>vlan0.10</vlanif></vlan></vlans>",
         "<vlans><vlan>: a VLAN device with no <tag>, not translated"),
        ("<laggs><lagg><members>igb1,igb2</members></lagg></laggs>",
         "<laggs><lagg>: a LAGG with no <laggif>, not translated"),
        ("<staticroutes><route><network>203.0.113.0/24</network></route></staticroutes>",
         "<staticroutes><route>: a static route with no <network> or no <gateway>, "
         "not translated; the job is partial for this"),
        ("<staticroutes><route><network>203.0.113.0/24</network><gateway>GW9</gateway>"
         "</route></staticroutes>",
         "<staticroutes><route>: a static route through a gateway with no address (a "
         "dynamic one, a disabled one, or one this config does not have), not translated"
         "; the job is partial for this"),
        ("<gateways><gateway_item><name>GW</name><gateway>192.0.2.254</gateway>"
         "</gateway_item></gateways>",
         "<gateways><gateway_item>: a gateway that is not the default and that no "
         "static route here goes through, not translated"),
        ("<OPNsense><Gateways><gateway_item><name>GW</name><gateway>fakeName</gateway>"
         "</gateway_item></Gateways></OPNsense>",
         "<OPNsense><Gateways><gateway_item>: a gateway whose <gateway> is not an "
         "address, not translated"),
        ("<gateways><gateway_item><name>GW</name><gateway>fakeName</gateway>"
         "<defaultgw>1</defaultgw></gateway_item></gateways>",
         "<gateways><gateway_item>: a gateway whose <gateway> is not an address, "
         "not translated; the job is partial for this"),
        ("<gateways><gateway_item><name>GW</name><gateway>dynamic</gateway>"
         "<defaultgw>1</defaultgw></gateway_item></gateways>",
         "<gateways><gateway_item>: a default gateway that an interface learns other "
         "than by DHCP, not translated; the job is partial for this"),
    ],
)
def test_an_element_a_reader_cannot_read_is_said(body: str, row: str) -> None:
    """An element a reader cannot make anything of is a row that says
    why, and nothing in the tree."""
    tree = get_codec("opnsense").parse(f"<opnsense>{body}</opnsense>")
    assert tree.dropped_tier3_sections == [row]
    assert not (tree.local_users or tree.radius_servers or tree.vlans or tree.lags
                or tree.static_routes)


def test_a_dynamic_gateway_is_read() -> None:
    """A gateway learned by DHCP is read: the interface that learns it
    is a DHCP client.  What else it holds is a row."""
    text = (
        "<opnsense><interfaces><wan><enable/><if>igb0</if><ipaddr>{ipaddr}</ipaddr></wan>"
        "</interfaces><gateways><gateway_item><name>WAN_GW</name><gateway>dynamic</gateway>"
        "<interface>wan</interface><defaultgw>1</defaultgw>"
        "<monitor_disable>1</monitor_disable></gateway_item></gateways></opnsense>"
    )
    setting = "<gateways><gateway_item><monitor_disable>"
    assert [row for row in _rows(text.format(ipaddr="dhcp")) if "gateway" in row] == [setting]
    # Learned by PPPoE, no output has the client that would learn it.
    rows = [row for row in _rows(text.format(ipaddr="pppoe")) if "gateway" in row]
    assert setting in rows
    assert [holds_the_job(row) for row in rows if row != setting] == [True]


def test_every_dns_server_of_a_dhcp_zone_is_read() -> None:
    """A DHCP zone's servers are read from every ``<dnsserver>``, as
    OPNsense writes them, and from one that lists several."""
    text = (
        "<opnsense><interfaces><lan><if>igb1</if><ipaddr>192.0.2.1</ipaddr>"
        "<subnet>24</subnet></lan></interfaces><dhcpd><lan><enable/>"
        "<range><from>192.0.2.100</from><to>192.0.2.200</to></range>"
        "<dnsserver>192.0.2.53</dnsserver><dnsserver>198.51.100.53, 198.51.100.54</dnsserver>"
        "</lan></dhcpd></opnsense>"
    )
    tree = get_codec("opnsense").parse(text)
    assert [pool.dns_servers for pool in tree.dhcp_servers] == [
        ["192.0.2.53", "198.51.100.53", "198.51.100.54"],
    ]
    assert tree.dropped_tier3_sections == []


# ---------------------------------------------------------------------------
# The checks can fail
# ---------------------------------------------------------------------------


def test_the_experiment_fails_for_a_child_left_out_of_a_table(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Were a zone's ``<descr>`` left out of its table, it would be a row,
    and taking out what the rows name would move the tree."""
    monkeypatch.setattr(pp, "_ZONE_TAKES", pp._ZONE_TAKES - {"descr"})
    with pytest.raises(AssertionError):
        _check_the_rows_name_nothing_read(HAND)
    with pytest.raises(AssertionError):
        test_the_parsers_tables_are_the_typed_ones()


def test_the_rows_fail_for_a_child_taken_that_nothing_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Were a zone's ``<blockpriv>`` taken, it would have no row: HAND's
    rows and the comparison of the tables fail."""
    monkeypatch.setattr(pp, "_ZONE_TAKES", pp._ZONE_TAKES | {"blockpriv"})
    with pytest.raises(AssertionError):
        test_hand_gives_its_rows()
    with pytest.raises(AssertionError):
        test_the_parsers_tables_are_the_typed_ones()


def test_the_check_of_a_child_fails_for_one_nothing_reads() -> None:
    """A table that named ``<media>`` would hold a child that moves
    nothing: the check of each child fails for it."""
    with pytest.raises(AssertionError):
        _check_the_child_moves("_ZONE_TAKES", "media")


def test_the_rows_fail_without_them(monkeypatch: pytest.MonkeyPatch) -> None:
    """With what the readers skip taken out of the rows, HAND's rows are
    not the ones worked out, and the committed inputs say none."""
    monkeypatch.setattr(pp, "_what_readers_skip", lambda read: [])
    with pytest.raises(AssertionError):
        test_hand_gives_its_rows()
    with pytest.raises(AssertionError):
        test_the_committed_inputs_have_such_rows()
