"""An OPNsense element that nothing translates is a row, by its path.

The OPNsense parser reads the interfaces, VLANs, LAGGs, virtual IPs,
DHCP pools, gateways and static routes, SNMP, NTP and a few settings of
``<system>``.  The detector of Tier-3 sections gave a row to eight tags
wherever the text held them -- ``<ipsec></ipsec>``, an empty section,
was a row for IPsec, and ``<ipsec/>``, the same element, was none.
Every other element was in no output and no row -- the DNS resolver,
certificates, HA sync, Kea DHCP, the SSH and web GUI settings, groups
-- in jobs that said ``completed``.

Now each element at the top of the document, under ``<system>`` and
under ``<OPNsense>``, that no reader takes is a row
(``_tier3_detection.unread_element_rows``): its path as XML writes it,
the last tag ``<tag/>`` where nothing of the path holds a text or an
element, never an attribute, a text or a child.  A tag the detector
names is the walk's row where the walk meets it, and the detector's
where it is deeper.

The check reads the document with another XML reader (DOM, not
ElementTree) and lists of the elements the parser reads, typed here,
and holds the rows to it.  Two experiments hold the lists to the
parser: with every element the rows name taken out, the tree is what
it was; and each element the lists call read moves the tree when it is
taken out.  The check is handed the parser with the rows taken out,
with a row for an element that is read, with an element that is not
read taken for read, with the detector's row kept for a tag the walk
met and with every element taken to hold something, and has to fail.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from xml.etree import ElementTree as ET

import pytest
from defusedxml import ElementTree as DET
from defusedxml import minidom

from netcanon.migration import _tier3_detection as t3
from netcanon.migration._tier3_detection import LEFT_OUT_ROWS_SHOWN
from netcanon.migration.codecs.opnsense import parse as pp
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_vlan_members_reach_the_output import CAPTURES

pytestmark = pytest.mark.unit

#: The elements under the root that a reader of the parser takes, with
#: everything under them, typed from ``parse_intent``.
READ = frozenset({"interfaces", "virtualip", "ntpd", "vlans", "dhcpd", "laggs", "snmpd"})

#: The elements the route reader takes wherever they are, in any case.
READ_ANYWHERE = frozenset({"gateways", "staticroutes"})

#: The elements whose children are each looked at, and those of the
#: children a reader takes.
READ_UNDER = {
    "system": frozenset({
        "hostname", "domain", "timezone", "dnsserver", "authserver", "user", "timeservers",
    }),
    "OPNsense": frozenset({"netsnmp"}),
}

#: The document's own: its schema's version and its revision.
THE_DOCUMENTS_OWN = frozenset({"version", "revision"})

#: The detector's rows, in its order.
DETECTOR = (
    "<filter>", "<nat>", "<ipsec>", "<openvpn>", "<wireguard>", "<shaper>",
    "<load_balancer>", "<captiveportal>",
)

#: What the VLAN reader asks of an element that is otherwise not read:
#: the names of the bridges, to tell a VLAN on a bridge from one on a
#: port.  No bridge is translated, so ``<bridges>`` is a row; taken out,
#: it can move the type of a VLAN's parent.
CONSULTED = frozenset({"bridges"})

_A_TAG = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}")
_A_SHOWN_TAG = r"(?:[A-Za-z_][A-Za-z0-9_.-]{0,63}|\?)"
_AN_ELEMENT_ROW = re.compile(rf"\A(?:<{_A_SHOWN_TAG}>)*<{_A_SHOWN_TAG}/?>\Z")
_A_MORE_ROW = re.compile(r"\A\([1-9][0-9]* more elements not read; not listed\)\Z")

OPNSENSE_CAPTURES = [path for codec, _, path in CAPTURES if codec == "opnsense"]

CONFIG = "\n".join((
    '<?xml version="1.0"?>',
    "<opnsense>",
    "  <version>24.7</version>",
    "  <revision><time>1700000000.0</time><description>fakeChange</description></revision>",
    "  <trigger_initial_wizard/>",
    "  <system>",
    "    <hostname>fw1</hostname>",
    "    <domain>example.test</domain>",
    "    <timeservers>192.0.2.123</timeservers>",
    "    <ipv6allow/>",
    "    <ssh><port>22</port><fakeKey>fakeSshKeyValue</fakeKey></ssh>",
    "    <group><name>fakeAdmins</name><member>0</member></group>",
    "    <group><name>fakeOthers</name></group>",
    "    <webgui><protocol>https</protocol></webgui>",
    "  </system>",
    "  <interfaces>",
    "    <lan><if>igb1</if><ipaddr>192.0.2.1</ipaddr><subnet>24</subnet><enable>1</enable></lan>",
    "  </interfaces>",
    "  <unbound><enable>1</enable><fakeSecret>fakeUnboundValue</fakeSecret></unbound>",
    "  <ipsec/>",
    "  <nat></nat>",
    "  <filter><rule><descr>fakeRule</descr></rule></filter>",
    "  <cert><descr>fakeCert</descr><prv>fakePrivateKeyValue</prv></cert>",
    "  <dhcpd><opt9><enable>1</enable><range><from>198.51.100.10</from>"
    "<to>198.51.100.20</to></range></opt9></dhcpd>",
    '  <OPNsense>',
    '    <Kea version="1.0.0"><dhcp4><general><enabled>0</enabled></general></dhcp4></Kea>',
    '    <DHCRelay version="1.0.1"/>',
    '    <TrafficShaper version="1.0.3"><shaper><pipe>fakePipe</pipe></shaper></TrafficShaper>',
    '    <Gateways version="1.0.0"><gateway_item><name>GW</name>'
    "<gateway>192.0.2.254</gateway><defaultgw>1</defaultgw>"
    "<interface>lan</interface></gateway_item></Gateways>",
    "  </OPNsense>",
    "  <rrd><enable/></rrd>",
    "</opnsense>",
    "",
))

#: CONFIG's rows: the detector's for ``<shaper>``, deeper than the walk
#: looks; the DHCP reader's for a zone with no device; each element
#: nothing reads, in the order met; and last the gateway's
#: ``<interface>``, which the route reader does not take.  ``<nat></nat>``
#: holds nothing, and the detector's ``<nat>`` gives way to the walk's
#: ``<nat/>``.
CONFIG_ROWS = [
    "<shaper>",
    "<dhcpd><opt9>: no <opt9> in <interfaces>, so its DHCP pool has no interface",
    "filter in use: <filter>, 1 rule(s) in force (allow rules included); "
    "the job is partial for this",
    "<trigger_initial_wizard/>",
    "<system><ipv6allow/>",
    "<system><ssh>",
    "<system><group>",
    "<system><webgui>",
    "<unbound>",
    "<ipsec/>",
    "<nat/>",
    "<filter>",
    "<cert>",
    "<OPNsense><Kea>",
    "<OPNsense><DHCRelay/>",
    "<OPNsense><TrafficShaper>",
    "<rrd>",
    "<OPNsense><Gateways><gateway_item><interface>",
]

#: The distinct rows of this kind over the committed inputs, counted.
COMMITTED_ELEMENT_ROWS = 97


def _the_document(text: str) -> str:
    """*text* from its ``<opnsense`` to its last ``</opnsense>``: what a
    shell put around a backup is not the document."""
    start = text.index("<opnsense")
    end = text.rindex("</opnsense>") + len("</opnsense>")
    return text[start:end]


def _elements(node: minidom.Node) -> list[minidom.Node]:
    return [child for child in node.childNodes if child.nodeType == child.ELEMENT_NODE]


def _shown(node: minidom.Node) -> str:
    """A tag as a row shows it: a namespaced one, or one of another
    shape, is ``?``."""
    tag = node.tagName
    return tag if node.namespaceURI is None and _A_TAG.fullmatch(tag) else "?"


def _holds(node: minidom.Node) -> bool:
    """Whether *node* holds an element, or text that is not white space."""
    return any(
        child.nodeType == child.ELEMENT_NODE
        or (
            child.nodeType in (child.TEXT_NODE, child.CDATA_SECTION_NODE)
            and child.data.strip()
        )
        for child in node.childNodes
    )


def _unread(node: minidom.Node, place: str) -> bool:
    """Whether no reader takes the element *node*, at *place* (``""`` is
    the top)."""
    tag = _shown(node)
    if tag.lower() in READ_ANYWHERE:
        return False
    if not place:
        return tag not in READ and tag not in THE_DOCUMENTS_OWN and tag not in READ_UNDER
    return tag not in READ_UNDER[place]


def _by_hand(text: str) -> tuple[list[str], list[str]]:
    """The detector's rows that stand, and the rows of the elements no
    reader takes, in the order met, read with DOM."""
    root = minidom.parseString(_the_document(text)).documentElement
    holds: dict[tuple[str, ...], bool] = {}
    met: set[str] = set()
    for child in _elements(root):
        tag = _shown(child)
        met.add(tag)
        if tag in READ_UNDER:
            for grandchild in _elements(child):
                met.add(_shown(grandchild))
                if _unread(grandchild, tag):
                    path = (tag, _shown(grandchild))
                    holds[path] = holds.get(path, False) or _holds(grandchild)
        elif _unread(child, ""):
            holds[(tag,)] = holds.get((tag,), False) or _holds(child)
    rows = [
        "".join(f"<{tag}>" for tag in path[:-1])
        + (f"<{path[-1]}>" if held else f"<{path[-1]}/>")
        for path, held in holds.items()
    ]
    standing = [row for row in DETECTOR if row in text and row[1:-1] not in met]
    return standing, rows


def _under_a_reader(row: str) -> bool:
    """Whether *row* is the path of a child of an element a reader takes
    -- an element of READ, of READ_ANYWHERE wherever it is, or of
    READ_UNDER -- which ``test_what_a_reader_skips.py`` checks, and not
    an element of the walk this module checks.  The element a reader
    takes is not its own child: a row for it is the walk's."""
    path = re.findall(r"<([^<>/]+)/?>", row)
    for end in range(1, len(path)):
        head = path[:end]
        if head[-1].lower() in READ_ANYWHERE:
            return True
        if len(head) == 1 and head[0] in READ:
            return True
        if len(head) == 2 and head[1] in READ_UNDER.get(head[0], ()):
            return True
    return False


def _check_every_unread_element_is_said(text: str) -> list[str]:
    """The detector's rows that stand come first, each element nothing
    reads is said by a row of its kind after every other row of the
    walk, in the order met, and each such row says one; past
    ``LEFT_OUT_ROWS_SHOWN`` the rest are counted in one row.  The rows
    for what a reader skips inside an element it takes follow the walk's
    and are not this check's (:func:`_under_a_reader`): where there are
    any, the walk's rows here are fewer than ``LEFT_OUT_ROWS_SHOWN``.
    Returns the rows of this kind."""
    rows = get_codec("opnsense").parse(text).dropped_tier3_sections
    standing, unread = _by_hand(text)
    expected = list(unread)
    if len(expected) > LEFT_OUT_ROWS_SHOWN:
        unlisted = len(expected) - LEFT_OUT_ROWS_SHOWN
        expected[LEFT_OUT_ROWS_SHOWN:] = [f"({unlisted} more elements not read; not listed)"]
    walks = [row for row in rows if not _under_a_reader(row)]
    assert walks[: len(standing)] == standing
    assert walks[len(walks) - len(expected):] == expected
    assert [
        row for row in walks if _AN_ELEMENT_ROW.match(row) or _A_MORE_ROW.match(row)
    ] == [*standing, *expected]
    return unread


def _without(text: str, gone: Callable[[ET.Element, str], bool]) -> tuple[str, str]:
    """*text*'s document written again, whole and with each element at
    the walk's places that *gone* names taken out (given the element and
    its place, ``""`` for the top)."""
    def rewrite(cut: bool) -> str:
        root = DET.fromstring(_the_document(text))
        for child in list(root):
            if child.tag in READ_UNDER:
                for grandchild in list(child):
                    if cut and gone(grandchild, child.tag):
                        child.remove(grandchild)
            elif cut and gone(child, ""):
                root.remove(child)
        return ET.tostring(root, encoding="unicode")

    return rewrite(False), rewrite(True)


def _tree(text: str) -> dict:
    """What the parser makes of *text*, but its rows."""
    return get_codec("opnsense").parse(text).model_dump(exclude={"dropped_tier3_sections"})


def _a_row_names(element: ET.Element, place: str) -> bool:
    """Whether the walk gives *element*, at *place*, a row, by the typed
    lists; an element the VLAN reader consults is kept."""
    tag = element.tag if isinstance(element.tag, str) else "?"
    if tag in CONSULTED or tag.lower() in READ_ANYWHERE:
        return False
    if not place:
        return tag not in READ and tag not in THE_DOCUMENTS_OWN and tag not in READ_UNDER
    return tag not in READ_UNDER[place]


# ---------------------------------------------------------------------------
# The rows
# ---------------------------------------------------------------------------


def test_each_element_nothing_reads_is_a_row() -> None:
    """CONFIG's rows are the detector's that stand, the reader's and the
    elements nothing reads; and what its elements that are read state is
    in the tree."""
    tree = get_codec("opnsense").parse(CONFIG)
    assert tree.dropped_tier3_sections == CONFIG_ROWS
    _check_every_unread_element_is_said(CONFIG)
    assert tree.hostname == "fw1"
    assert tree.ntp_servers == ["192.0.2.123"]
    assert [route.destination for route in tree.static_routes] == ["0.0.0.0/0"]


def test_a_row_shows_no_value() -> None:
    """A row is a path: a text, an attribute or a child of the element is
    not in it."""
    rows = get_codec("opnsense").parse(CONFIG).dropped_tier3_sections
    assert not [
        row for row in rows
        if "fake" in row.lower() or "1.0." in row or "https" in row or "pipe" in row
    ], rows


def test_the_rows_do_not_hang_on_how_the_xml_is_written() -> None:
    """``<ipsec/>``, ``<ipsec></ipsec>`` and ``<ipsec>`` with white space
    in it are one element, which holds nothing, and one row; an element
    that holds only attributes holds nothing either; one that holds text
    or an element holds something."""
    def rows(body: str) -> list[str]:
        text = f"<opnsense><system><hostname>fw1</hostname></system>{body}</opnsense>"
        return get_codec("opnsense").parse(text).dropped_tier3_sections

    for empty in ("<ipsec/>", "<ipsec></ipsec>", "<ipsec>\n  </ipsec>", '<ipsec version="1"/>'):
        assert rows(empty) == ["<ipsec/>"], empty
    for holding in ("<ipsec>1</ipsec>", "<ipsec><phase1/></ipsec>", "<ipsec><![CDATA[x]]></ipsec>"):
        assert rows(holding) == ["<ipsec>"], holding


def test_one_path_written_twice_is_one_row() -> None:
    """Two elements of one path are one row, which holds something where
    either does."""
    def rows(body: str) -> list[str]:
        return get_codec("opnsense").parse(f"<opnsense>{body}</opnsense>").dropped_tier3_sections

    assert rows("<syslog/><syslog/>") == ["<syslog/>"]
    assert rows("<syslog/><syslog><x>1</x></syslog>") == ["<syslog>"]
    assert rows("<system><group/><group><name>a</name></group></system>") == ["<system><group>"]


def test_a_tag_of_another_shape_is_a_question_mark() -> None:
    """A namespaced tag, a tag with a letter outside ASCII and one past
    64 characters are each shown as ``?``."""
    long = "a" * 65
    text = (
        '<opnsense xmlns:f="urn:example:fake"><f:thing>1</f:thing>'
        f"<ünbound>1</ünbound><{long}/></opnsense>"
    )
    rows = get_codec("opnsense").parse(text).dropped_tier3_sections
    assert rows == ["<?>"]
    _check_every_unread_element_is_said(text)


def test_the_documents_own_elements_have_no_row() -> None:
    """``<version>`` and ``<revision>`` say what the document is, not what
    the device does."""
    text = "<opnsense><version>24.7</version><revision><time>1</time></revision></opnsense>"
    assert get_codec("opnsense").parse(text).dropped_tier3_sections == []


def test_the_rows_are_bounded() -> None:
    """Past ``LEFT_OUT_ROWS_SHOWN`` paths one row counts the rest."""
    kinds = LEFT_OUT_ROWS_SHOWN + 100
    text = "<opnsense>" + "".join(f"<kind{n}>1</kind{n}>" for n in range(kinds)) + "</opnsense>"
    rows = get_codec("opnsense").parse(text).dropped_tier3_sections
    assert len(rows) == LEFT_OUT_ROWS_SHOWN + 1
    assert rows[-1] == "(100 more elements not read; not listed)"
    _check_every_unread_element_is_said(text)


def test_the_committed_inputs_give_their_rows() -> None:
    """Over the committed OPNsense inputs each element nothing reads is a
    row and each row an element nothing reads, and the rows of this kind
    number what is counted here."""
    assert OPNSENSE_CAPTURES
    found: set[str] = set()
    for path in OPNSENSE_CAPTURES:
        found.update(_check_every_unread_element_is_said(path.read_text(encoding="utf-8")))
    assert len(found) == COMMITTED_ELEMENT_ROWS


def test_a_job_says_the_rows() -> None:
    """A job from OPNsense says them, and what those elements hold is in
    no output."""
    job = run_plan_with_checked_names(
        get_codec("opnsense"), get_codec("juniper_junos"), CONFIG, port_rename_map={},
    )
    assert job.rendered, job.error
    for row in CONFIG_ROWS:
        assert row in job.dropped_tier3_sections, row
    for value in ("fakeSshKeyValue", "fakeUnboundValue", "fakePrivateKeyValue", "fakeAdmins"):
        assert value not in job.rendered, value


def test_a_document_of_settings_nothing_reads_is_completed() -> None:
    """An element's row is a sign that the text was an OPNsense document
    (its root says so): a job of nothing but such elements is said, and
    ``completed``."""
    job = run_plan_with_checked_names(
        get_codec("opnsense"), get_codec("juniper_junos"),
        "<opnsense><unbound><enable>1</enable></unbound></opnsense>", port_rename_map={},
    )
    assert job.dropped_tier3_sections == ["<unbound>"]
    assert job.status is MigrationJobStatus.completed


def test_the_codec_reads_with_the_parser() -> None:
    """The codec's parse is the parser's: the detector's rows are put in
    by the parser, once, and the codec adds none."""
    assert get_codec("opnsense").parse(CONFIG).dropped_tier3_sections == (
        pp.parse_intent(CONFIG).dropped_tier3_sections
    )


# ---------------------------------------------------------------------------
# The lists are the parser's
# ---------------------------------------------------------------------------


def test_the_parsers_lists_are_the_typed_ones() -> None:
    """The parser's lists are the ones typed here, and the detector's tags
    are DETECTOR."""
    assert pp._READ == READ
    assert pp._READ_ANYWHERE == READ_ANYWHERE
    assert pp._READ_UNDER == READ_UNDER
    assert pp._THE_DOCUMENTS_OWN == THE_DOCUMENTS_OWN
    assert t3._OPNSENSE_TIER3_HEADERS == DETECTOR


@pytest.mark.parametrize(
    "text", [CONFIG, *OPNSENSE_CAPTURES],
    ids=["CONFIG", *(f"committed-{n}" for n in range(len(OPNSENSE_CAPTURES)))],
)
def test_what_the_rows_name_is_not_read(text: object) -> None:
    """With every element the rows name taken out -- but an element the
    VLAN reader consults -- the tree is what it was: no reader took it."""
    raw = text if isinstance(text, str) else text.read_text(encoding="utf-8")
    whole, cut = _without(raw, _a_row_names)
    assert cut != whole or not _by_hand(raw)[1]
    assert _tree(cut) == _tree(whole)


def test_the_bridges_are_consulted_and_said() -> None:
    """``<bridges>`` names the bridges, and a VLAN whose parent it names
    is on a bridge: taken out, the VLAN's parent is a port.  No bridge is
    translated, so it is a row all the same, beside the one that names
    the bridge and what it connects."""
    text = (
        "<opnsense><interfaces><lan><if>fakebr</if><ipaddr>192.0.2.1</ipaddr>"
        "<subnet>24</subnet></lan></interfaces>"
        "<bridges><bridged><members>igb1</members><bridgeif>fakebr</bridgeif></bridged></bridges>"
        "<vlans><vlan><if>fakebr</if><tag>10</tag><vlanif>vlan0.10</vlanif></vlan></vlans>"
        "</opnsense>"
    )
    whole, cut = _without(text, lambda element, place: not place and element.tag == "bridges")
    assert _tree(cut) != _tree(whole)
    named, element = get_codec("opnsense").parse(text).dropped_tier3_sections
    assert named.startswith("<bridges> fakebr: it connects igb1, ")
    assert element == "<bridges>"


#: For each element the lists call read, a fragment beside BASE that it
#: moves the tree with: taken out, the tree is not what it was.
BASE = "".join((
    "<system><hostname>fw1</hostname><domain>example.test</domain>",
    "<timezone>Etc/UTC</timezone><dnsserver>192.0.2.53</dnsserver>",
    "<timeservers>192.0.2.123 198.51.100.7</timeservers>",
    "<authserver><type>radius</type><host>192.0.2.10</host>",
    "<radius_secret>fakeRadiusSecret</radius_secret></authserver>",
    "<user><name>fakeUser</name><scope>user</scope></user></system>",
    "<interfaces><lan><if>igb1</if><ipaddr>192.0.2.1</ipaddr><subnet>24</subnet>",
    "<enable>1</enable></lan></interfaces>",
))
MOVES: dict[tuple[str, ...], str] = {
    ("system", "hostname"): "",
    ("system", "domain"): "",
    ("system", "timezone"): "",
    ("system", "dnsserver"): "",
    ("system", "timeservers"): "",
    ("system", "authserver"): "",
    ("system", "user"): "",
    ("interfaces",): "",
    ("ntpd",): "<ntpd><noselect>198.51.100.7</noselect></ntpd>",
    ("virtualip",): (
        "<virtualip><vip><mode>carp</mode><interface>lan</interface><vhid>1</vhid>"
        "<subnet>192.0.2.254</subnet><subnet_bits>24</subnet_bits><advskew>0</advskew>"
        "<advbase>1</advbase></vip></virtualip>"
    ),
    ("vlans",): "<vlans><vlan><if>igb1</if><tag>10</tag><vlanif>igb1.10</vlanif></vlan></vlans>",
    ("dhcpd",): (
        "<dhcpd><lan><enable>1</enable><range><from>192.0.2.100</from>"
        "<to>192.0.2.200</to></range></lan></dhcpd>"
    ),
    ("laggs",): (
        "<laggs><lagg><members>igb2,igb3</members><laggif>lagg0</laggif>"
        "<proto>lacp</proto></lagg></laggs>"
    ),
    ("snmpd",): "<snmpd><enable/><syslocation>fakeRoom</syslocation></snmpd>",
    ("OPNsense", "netsnmp"): (
        "<OPNsense><netsnmp><general><enabled>1</enabled><syslocation>fakeRoom</syslocation>"
        "</general></netsnmp></OPNsense>"
    ),
    ("staticroutes",): (
        "<staticroutes><route><network>203.0.113.0/24</network>"
        "<gateway>192.0.2.254</gateway></route></staticroutes>"
    ),
    ("gateways",): (
        "<gateways><gateway_item><name>GW</name><gateway>192.0.2.254</gateway>"
        "<defaultgw>1</defaultgw><interface>lan</interface></gateway_item></gateways>"
    ),
    ("OPNsense", "Gateways"): (
        "<OPNsense><Gateways><gateway_item><name>GW</name><gateway>192.0.2.254</gateway>"
        "<defaultgw>1</defaultgw><interface>lan</interface></gateway_item></Gateways></OPNsense>"
    ),
}


def test_moves_has_a_case_for_each_element_read() -> None:
    """MOVES has a case for each element the lists call read, and no other."""
    read = {
        *((tag,) for tag in READ | READ_ANYWHERE),
        *((place, tag) for place, tags in READ_UNDER.items() for tag in tags),
        ("OPNsense", "Gateways"),
    }
    assert set(MOVES) == read


@pytest.mark.parametrize("path", list(MOVES), ids=["/".join(path) for path in MOVES])
def test_each_element_read_moves_the_tree(path: tuple[str, ...]) -> None:
    """Taken out, an element the lists call read is missed: no row of
    the walk says an element that a reader takes."""
    text = f"<opnsense>{BASE}{MOVES[path]}</opnsense>"

    def gone(element: ET.Element, place: str) -> bool:
        return (*((place,) if place else ()), element.tag) == path

    whole, cut = _without(text, gone)
    assert cut != whole
    assert _tree(cut) != _tree(whole)
    rows = get_codec("opnsense").parse(text).dropped_tier3_sections
    assert not [
        row for row in rows if _AN_ELEMENT_ROW.match(row) and not _under_a_reader(row)
    ], rows


def test_a_row_under_a_reader_is_told_from_the_walks() -> None:
    """:func:`_under_a_reader` takes a child of an element a reader takes,
    and never that element or an element of the walk."""
    assert _under_a_reader("<interfaces><wan><media/>")
    assert _under_a_reader("<snmpd><fakeSetting>")
    assert _under_a_reader("<OPNsense><netsnmp><user>")
    assert _under_a_reader("<system><user><descr>")
    assert _under_a_reader("<OPNsense><Gateways><gateway_item><interface>")
    assert _under_a_reader("<fake><gateways><gateway_item><weight>")
    assert not _under_a_reader("<interfaces>")
    assert not _under_a_reader("<OPNsense><Gateways>")
    assert not _under_a_reader("<system><ssh>")
    assert not _under_a_reader("<OPNsense><Kea>")
    assert not _under_a_reader("<OPNsense><netsnmp>")
    assert not _under_a_reader("<unbound>")


# ---------------------------------------------------------------------------
# The check can fail
# ---------------------------------------------------------------------------


def test_the_check_fails_without_the_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the rows taken out, the check fails."""
    monkeypatch.setattr(pp, "unread_element_rows", lambda labels: [])
    with pytest.raises(AssertionError):
        _check_every_unread_element_is_said(CONFIG)


def test_the_check_fails_for_a_row_of_an_element_that_is_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A row for an element a reader takes says no element nothing reads:
    the check fails."""
    real = pp.unread_element_rows
    monkeypatch.setattr(pp, "unread_element_rows", lambda labels: real(["<interfaces>", *labels]))
    with pytest.raises(AssertionError):
        _check_every_unread_element_is_said(CONFIG)


def test_the_check_fails_for_an_element_taken_for_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """Were ``<unbound>`` taken for read, it would have no row: the check
    fails, and so does the comparison of the lists."""
    monkeypatch.setattr(pp, "_READ", frozenset({*pp._READ, "unbound"}))
    with pytest.raises(AssertionError):
        _check_every_unread_element_is_said(CONFIG)
    with pytest.raises(AssertionError):
        test_the_parsers_lists_are_the_typed_ones()


def test_the_check_fails_for_a_detector_row_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    """Were the detector's ``<nat>`` kept beside the walk's ``<nat/>``,
    the empty section would be said to hold NAT: the check fails."""
    monkeypatch.setattr(pp, "opnsense_detector_tag", lambda row: "")
    with pytest.raises(AssertionError):
        _check_every_unread_element_is_said(CONFIG)


def test_the_check_fails_for_every_element_holding(monkeypatch: pytest.MonkeyPatch) -> None:
    """Were every element taken to hold something, ``<ipsec/>`` would be
    ``<ipsec>``: the check fails."""
    monkeypatch.setattr(pp, "_holds_something", lambda element: True)
    with pytest.raises(AssertionError):
        _check_every_unread_element_is_said(CONFIG)


def test_the_experiment_fails_for_a_row_of_an_element_read() -> None:
    """Were ``<interfaces>`` given a row, taking out what the rows name
    would move the tree: the experiment fails."""
    def also_interfaces(element: ET.Element, place: str) -> bool:
        return _a_row_names(element, place) or (not place and element.tag == "interfaces")

    whole, cut = _without(CONFIG, also_interfaces)
    assert _tree(cut) != _tree(whole)
