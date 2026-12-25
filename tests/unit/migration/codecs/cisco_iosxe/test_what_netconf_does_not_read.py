"""What an IOS-XE NETCONF document states that the parser does not read
is said, a row each, and what it reads has no row.

The parser reads the OpenConfig interface list and the native SNMP
container; until these rows, a switchport, a LAG member's aggregate id,
a VLAN interface's routed-vlan addresses, an interface's MTU and every
native element but SNMP were left out with nothing said.  And every
sub-interface's addresses were put on its port, its 802.1Q tag unread:
a sub-interface whose index is not 0 is now an interface of its own.

The oracle is an experiment, not the parser's table: each element of a
document typed here is taken out in turn and the document parsed again.
An element whose removal leaves the tree as it was is not read, and has
a row (its own or an ancestor's); an element whose removal changes the
tree is read, and has none.  The few elements that are read and still
change nothing when taken out (another element states the same value)
are typed by hand below and compared for equality.  Not reached here:
the SNMP container and a VRRP group, whose readers give rows of their
own (``test_snmp.py``, ``test_vrrp.py``).
"""

from __future__ import annotations

import copy
import random
from collections.abc import Iterable, Iterator
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from netcanon.migration.codecs import get_codec
from netcanon.migration.codecs.base import ParseError
from netcanon.migration.codecs.cisco_iosxe import not_read
from netcanon.migration.codecs.cisco_iosxe.codec import _find_interfaces
from netcanon.services.migration_pipeline import run_plan

_REPO = Path(__file__).resolve().parents[5]

_DOCUMENT = """<?xml version="1.0" encoding="UTF-8"?>
<rpc-reply xmlns="urn:ietf:params:xml:ns:netconf:base:1.0" message-id="7">
  <data>
    <interfaces xmlns="http://openconfig.net/yang/interfaces">
      <interface>
        <name>GigabitEthernet1/0/1</name>
        <config>
          <name>GigabitEthernet1/0/1</name>
          <description>to the access switch</description>
          <enabled>false</enabled>
          <mtu>9000</mtu>
          <loopback-mode>false</loopback-mode>
        </config>
        <ethernet xmlns="http://openconfig.net/yang/interfaces/ethernet">
          <config><aggregate-id>Port-channel1</aggregate-id></config>
          <switched-vlan xmlns="http://openconfig.net/yang/vlan">
            <config>
              <interface-mode>TRUNK</interface-mode>
              <native-vlan>10</native-vlan>
              <trunk-vlans>20</trunk-vlans>
            </config>
          </switched-vlan>
        </ethernet>
        <state><oper-status>UP</oper-status></state>
      </interface>
      <interface>
        <name>Vlan20</name>
        <config><name>Vlan20</name><description>users</description></config>
        <routed-vlan xmlns="http://openconfig.net/yang/vlan">
          <ipv4 xmlns="http://openconfig.net/yang/interfaces/ip">
            <addresses>
              <address>
                <ip>192.0.2.1</ip>
                <config><ip>192.0.2.1</ip><prefix-length>24</prefix-length></config>
              </address>
            </addresses>
          </ipv4>
        </routed-vlan>
      </interface>
      <interface>
        <name>GigabitEthernet1/0/2</name>
        <config><name>GigabitEthernet1/0/2</name><description>routed port</description></config>
        <subinterfaces>
          <subinterface>
            <index>0</index>
            <config><index>0</index><description>unit zero</description></config>
            <ipv4 xmlns="http://openconfig.net/yang/interfaces/ip">
              <config><enabled>true</enabled></config>
              <addresses>
                <address>
                  <ip>198.51.100.1</ip>
                  <config><ip>198.51.100.1</ip><prefix-length>30</prefix-length></config>
                </address>
              </addresses>
            </ipv4>
            <ipv6 xmlns="http://openconfig.net/yang/interfaces/ip">
              <config><enabled>true</enabled></config>
            </ipv6>
          </subinterface>
          <subinterface>
            <index>100</index>
            <vlan xmlns="http://openconfig.net/yang/vlan">
              <config><vlan-id>100</vlan-id></config>
            </vlan>
            <ipv4 xmlns="http://openconfig.net/yang/interfaces/ip">
              <addresses>
                <address>
                  <ip>203.0.113.1</ip>
                  <config><ip>203.0.113.1</ip><prefix-length>29</prefix-length></config>
                </address>
              </addresses>
            </ipv4>
          </subinterface>
        </subinterfaces>
      </interface>
      <interface>
        <name>Loopback0</name>
        <config><name>Loopback0</name><description>router id</description></config>
      </interface>
    </interfaces>
    <native xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-native">
      <version>17.9</version>
      <hostname>edge-01</hostname>
      <ip><domain><name>example.net</name></domain></ip>
      <router><bgp><id>65001</id></bgp></router>
    </native>
  </data>
</rpc-reply>
"""

#: The rows the document has, in document order, typed by hand: a path
#: of tags, the last written ``<tag/>`` where the element holds nothing.
_ROWS = [
    "<rpc-reply><data><interfaces><interface><config><loopback-mode>",
    "<rpc-reply><data><interfaces><interface><ethernet>",
    "<rpc-reply><data><interfaces><interface><routed-vlan>",
    # Sub-interface 0's description is a second one of the port, which
    # has its own.
    "<rpc-reply><data><interfaces><interface><subinterfaces><subinterface><config>"
    "<description>",
    "<rpc-reply><data><interfaces><interface><subinterfaces><subinterface><ipv6>"
    "<config>",
    "<rpc-reply><data><native><hostname>",
    "<rpc-reply><data><native><ip>",
    "<rpc-reply><data><native><router>",
]

#: Elements that are read and change nothing when taken out, because
#: another element states the same thing; by path, written by hand.
_READ_AND_STATED_TWICE = {
    # The interface's name is its key; config/name repeats it.
    "rpc-reply/data/interfaces/interface/config/name": "the key states it",
    # An address's key and its config/ip are the same address.
    "rpc-reply/data/interfaces/interface/subinterfaces/subinterface/ipv4/"
    "addresses/address/ip": "config/ip states it",
    "rpc-reply/data/interfaces/interface/subinterfaces/subinterface/ipv4/"
    "addresses/address/config/ip": "the key states it",
    # Index 0 is what a sub-interface with no index is taken for.
    "rpc-reply/data/interfaces/interface/subinterfaces/subinterface/index":
        "0 is the index a sub-interface without one is given",
    "rpc-reply/data/interfaces/interface/subinterfaces/subinterface/config/index":
        "the key states it",
    # Sub-interface 0's config: its index is the key's, and its
    # description, a second one of the port, is a row of its own.
    "rpc-reply/data/interfaces/interface/subinterfaces/subinterface/config":
        "the key states its index; its description has a row",
    # The family's config says the family is on, beside an address of it.
    "rpc-reply/data/interfaces/interface/subinterfaces/subinterface/ipv4/config":
        "an address of the family says it is on",
    "rpc-reply/data/interfaces/interface/subinterfaces/subinterface/ipv4/config/"
    "enabled": "an address of the family says it is on",
}


#: Elements that are not configuration, and have no row: a native
#: ``<version>`` is the format the configuration is written in.
_NOT_CONFIGURATION = {"rpc-reply/data/native/version"}


def _local(tag: object) -> str:
    return tag.rpartition("}")[2] if isinstance(tag, str) else ""


def _parse(text: str):
    return get_codec("cisco_iosxe").parse(text)


def _tree(text: str) -> dict | None:
    """The tree *text* parses to, but its rows; ``None`` where the
    parser refuses it."""
    try:
        tree = _parse(text)
    except ParseError:
        return None
    return tree.model_dump(exclude={"dropped_tier3_sections"})


def _elements(root: ET.Element) -> list[tuple[int, list[str]]]:
    """Each element below *root*, by its index in document order, with
    its path of local names; not the SNMP container, a VRRP group or an
    operational ``<state>``, or what is below one."""
    out: list[tuple[int, list[str]]] = []

    def walk(element: ET.Element, path: list[str]) -> None:
        for child in element:
            local = _local(child.tag)
            if not local or local in ("state", "snmp-server", "vrrp-group"):
                continue
            out.append((order[id(child)], [*path, local]))
            walk(child, [*path, local])

    order = {id(element): index for index, element in enumerate(root.iter())}
    walk(root, [_local(root.tag)])
    return out


def _without(root: ET.Element, index: int) -> str:
    """The document *root* with the element at *index* taken out."""
    copied = copy.deepcopy(root)
    elements = list(copied.iter())
    target = elements[index]
    for parent in elements:
        if target in list(parent):
            parent.remove(target)
            break
    return ET.tostring(copied, encoding="unicode")


def _row_of(path: list[str], element: ET.Element) -> str:
    """The row an element at *path* is given, by hand: each tag
    ``<tag>``, the last ``<tag/>`` where it holds nothing."""
    holds = len(element) > 0 or bool((element.text or "").strip())
    *above, last = path
    return "".join(f"<{tag}>" for tag in above) + (f"<{last}>" if holds else f"<{last}/>")


def test_the_rows_are_the_elements_not_read() -> None:
    assert _parse(_DOCUMENT).dropped_tier3_sections == _ROWS


def test_an_element_not_read_has_a_row_and_one_read_has_none() -> None:
    """Take each element out in turn: the tree stays as it was exactly
    where a row stands for the element."""
    root = ET.fromstring(_DOCUMENT)
    whole = _tree(_DOCUMENT)
    rows = set(_parse(_DOCUMENT).dropped_tier3_sections)
    every = list(root.iter())
    unrowed_and_unchanged: set[str] = set()
    tried = 0
    for index, path in _elements(root):
        covered = _said(root, every, index, path, rows)
        unchanged = _tree(_without(root, index)) == whole
        tried += 1
        if unchanged and not covered:
            unrowed_and_unchanged.add("/".join(path))
            continue
        assert unchanged == covered, (
            f"{'/'.join(path)}: taken out, the tree "
            f"{'stays' if unchanged else 'changes'}, and a row "
            f"{'stands' if covered else 'does not stand'} for it"
        )
    assert tried > 40
    assert unrowed_and_unchanged == set(_READ_AND_STATED_TWICE)


def _said(
    root: ET.Element, every: list[ET.Element], index: int, path: list[str], rows: set[str],
) -> bool:
    """Whether a row stands for the element at *index*: its own, an
    ancestor's, or -- for an element that holds elements -- a row for
    each of them (or the element is not configuration)."""
    if "/".join(path) in _NOT_CONFIGURATION:
        return True
    if any(
        _row_of(path[:depth], _at(root, every, index, depth)) in rows
        for depth in range(2, len(path) + 1)
    ):
        return True
    element = every[index]
    children = [child for child in element if _local(child.tag)]
    return bool(children) and all(
        _said(root, every, every.index(child), [*path, _local(child.tag)], rows)
        for child in children
    )


def _at(root: ET.Element, every: list[ET.Element], index: int, depth: int) -> ET.Element:
    """The ancestor of the element at *index* whose path is *depth*
    long (the element itself at its own depth)."""
    parent_of = {id(child): parent for parent in every for child in parent}
    element = every[index]
    chain = [element]
    while chain[-1] is not root:
        chain.append(parent_of[id(chain[-1])])
    chain.reverse()
    return chain[depth - 1]


def test_a_row_holds_no_value() -> None:
    texts = {
        (element.text or "").strip()
        for element in ET.fromstring(_DOCUMENT).iter()
        if len((element.text or "").strip()) >= 2
    }
    for row in _parse(_DOCUMENT).dropped_tier3_sections:
        assert not [text for text in texts if text in row], row


def test_of_two_elements_where_one_is_read_the_other_has_the_row() -> None:
    """The reader takes the first ``<config>`` of an interface: the
    second is said, and the first is in the tree."""
    text = _DOCUMENT.replace(
        "<description>router id</description></config>",
        "<description>router id</description></config>"
        "<config><description>second</description></config>",
    )
    tree = _parse(text)
    assert "<rpc-reply><data><interfaces><interface><config>" in tree.dropped_tier3_sections
    loopback = next(i for i in tree.interfaces if i.name == "Loopback0")
    assert loopback.description == "router id"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("tests/fixtures/iosxe/get_config_simple.xml", []),
        ("tests/fixtures/synthetic/cisco_iosxe/kitchen_sink.xml", []),
    ],
)
def test_the_committed_documents(name: str, expected: list[str]) -> None:
    rows = _parse((_REPO / name).read_text(encoding="utf-8")).dropped_tier3_sections
    assert [row for row in rows if row.startswith("<")] == expected


def test_a_sub_interface_is_an_interface_of_its_own() -> None:
    """Sub-interface 100 is ``<port>.100`` with its tag and its address;
    the port keeps sub-interface 0's address alone."""
    by_name = {i.name: i for i in _parse(_DOCUMENT).interfaces}
    port = by_name["GigabitEthernet1/0/2"]
    unit = by_name["GigabitEthernet1/0/2.100"]
    assert [a.ip for a in port.ipv4_addresses] == ["198.51.100.1"]
    assert port.dot1q_vlan is None
    assert [(a.ip, a.prefix_length) for a in unit.ipv4_addresses] == [("203.0.113.1", 29)]
    assert unit.dot1q_vlan == 100


@pytest.mark.parametrize("tag", ["0", "4095", "ten", "12345", ""])
def test_a_tag_that_is_no_vlan_id_is_refused(tag: str) -> None:
    text = _DOCUMENT.replace("<vlan-id>100</vlan-id>", f"<vlan-id>{tag}</vlan-id>")
    with pytest.raises(ParseError, match="not a VLAN id"):
        _parse(text)


def test_the_rows_reach_the_job() -> None:
    job = run_plan(get_codec("cisco_iosxe"), get_codec("arista_eos"), _DOCUMENT)
    assert set(_ROWS) <= set(job.dropped_tier3_sections)


def test_a_document_the_parser_does_not_know_is_still_not_recognised() -> None:
    """An OPNsense document chosen as IOS-XE NETCONF has an
    ``<interfaces>`` the parser finds and reads nothing of: no row is
    made of it, so the job still says the input was not recognised."""
    text = (_REPO / "tests/fixtures/opnsense/config_simple.xml").read_text(encoding="utf-8")
    assert _parse(text).dropped_tier3_sections == []
    job = run_plan(get_codec("cisco_iosxe"), get_codec("arista_eos"), text)
    assert job.status.value == "partial"
    assert "No source constructs were recognized" in (job.error or "")


def test_a_document_nested_deep_is_walked_without_a_call_for_each_level() -> None:
    """A document is nested as deep as its text says.  The walk above
    what is read takes no call for each level (a call for each one ended
    the parse of a document the parser had read whole), and makes no
    row longer than its bound: past it an element is a row of its own."""
    depth = 20_000
    rows = _parse(
        "<rpc-reply><data>"
        + "<native>" * depth + "<hostname>r1</hostname>" + "</native>" * depth
        + '<interfaces xmlns="http://openconfig.net/yang/interfaces">'
        "<interface><name>Gi1</name></interface></interfaces></data></rpc-reply>"
    ).dropped_tier3_sections
    assert rows == ["<rpc-reply><data>" + "<native>" * 14]


#: Two interfaces and nothing else: the parser reads all of it.
_INTERFACES = (
    '<interfaces xmlns="http://openconfig.net/yang/interfaces">'
    "<interface><name>Gi1</name></interface><interface><name>Gi2</name></interface>"
    "</interfaces>"
)
_SNMP = "<snmp-server><location>lab</location></snmp-server>"
_CLOCK = "<clock><timezone><zone>EST</zone><hours>-5</hours></timezone></clock>"

#: What stands round what is read, and the rows it has, in order and
#: typed by hand.
_ROUND = {
    "nothing unread": (f"<data>{_INTERFACES}</data>", []),
    "one": (f"<data>{_INTERFACES}<vlans/></data>", ["<data><vlans/>"]),
    "three": (
        f"<data><a/>{_INTERFACES}<b><c/></b><native>{_SNMP}<hostname>r</hostname></native></data>",
        ["<data><a/>", "<data><b>", "<data><native><hostname>"],
    ),
    "more than three": (
        f"<data><a/><b/><native><c/>{_CLOCK}<d/>{_SNMP}<e/></native>{_INTERFACES}<f/></data>",
        [
            "<data><a/>", "<data><b/>", "<data><native><c/>", "<data><native><d/>",
            "<data><native><e/>", "<data><f/>",
        ],
    ),
    "one name under two parents": (
        f"<reply><x/><data><x/>{_INTERFACES}<native><x/>{_SNMP}</native></data></reply>",
        ["<reply><x/>", "<reply><data><x/>", "<reply><data><native><x/>"],
    ),
    # One row a path, however often it comes.
    "two alike but for their place": (
        f"<reply><data><x><y/></x></data><data>{_INTERFACES}<x><y/></x><x><y/></x></data></reply>",
        ["<reply><data>", "<reply><data><x>"],
    ),
    "the outermost element is what is read": (_INTERFACES, []),
    "beside the zone, and beside the block it is in": (
        f"<data><native>{_CLOCK.replace('<clock>', '<clock><summer-time/>')}<ntp/></native>"
        f"{_INTERFACES}</data>",
        ["<data><native><clock><summer-time/>", "<data><native><ntp/>"],
    ),
}


@pytest.mark.parametrize(("text", "expected"), _ROUND.values(), ids=_ROUND)
def test_the_rows_round_what_is_read(text: str, expected: list[str]) -> None:
    rows = _parse(text).dropped_tier3_sections
    assert [row.partition(" ")[0] for row in rows if row.startswith("<")] == expected


def _by_a_map(root: ET.Element, read: list[ET.Element]) -> set[int]:
    """``not_read._holding`` with the parent of every element at hand."""
    parent_of = {id(child): parent for parent in root.iter() for child in parent}
    holding = set()
    for element in read:
        while element is not None:
            holding.add(id(element))
            element = parent_of.get(id(element))
    return holding


def test_what_holds_a_read_element_is_what_a_map_of_parents_says() -> None:
    """Each element of the document alone, each two of them and each
    three that follow one another: one inside another, side by side, the
    outermost, the last."""
    root = ET.fromstring(_DOCUMENT)
    every = list(root.iter())
    asked = [[a] for a in every] + [[a, b] for a in every for b in every]
    asked += [list(three) for three in zip(every, every[1:], every[2:], strict=False)]
    for read in asked:
        assert not_read._holding(root, read) == _by_a_map(root, read)


def _made(seed: int) -> str:
    """A document made of elements the parser reads and elements it does
    not, one in another and beside one another.  Of a generator only
    ``random()`` is used: it gives the same numbers on every Python."""
    draw = random.Random(seed).random

    def some(depth: int) -> str:
        kind = draw()
        if depth > 4 or kind < 0.35:
            return f"<{'abcx'[int(draw() * 4)]}/>"
        if kind < 0.42:
            return _SNMP
        if kind < 0.49:
            return _CLOCK.replace("<timezone>", "<summer-time/><timezone>")
        if kind < 0.56:
            return _INTERFACES.replace("</name>", "</name>" + some(depth + 1), 1)
        name = ("native", "data", "a", "b", "state")[int(draw() * 5)]
        return f"<{name}>" + "".join(some(depth + 1) for _ in range(int(draw() * 5))) + f"</{name}>"

    return "<reply>" + "".join(some(1) for _ in range(1 + int(draw() * 4))) + _INTERFACES + "</reply>"


def test_the_rows_of_made_documents_are_those_a_map_of_parents_gives(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No committed document has a row, so these are made: and the
    documents and their rows are counted, or a maker that has gone
    empty would pass."""
    with_rows = more_than_three = rows = 0
    for seed in range(400):
        root = ET.fromstring(_made(seed))
        interfaces = _find_interfaces(root)
        assert interfaces is not None
        said = not_read.not_read_rows(root, interfaces)
        with monkeypatch.context() as by_a_map:
            by_a_map.setattr(not_read, "_holding", _by_a_map)
            assert said == not_read.not_read_rows(root, interfaces), seed
        with_rows += bool(said)
        more_than_three += len(said) > 3
        rows += len(said)
    assert (with_rows, more_than_three, rows) == (387, 128, 1233)


def test_one_walk_finds_them_all(monkeypatch: pytest.MonkeyPatch) -> None:
    """The steps do not grow with how many are looked for, no element is
    walked twice, and the walk ends at the last."""
    steps: list[int] = []

    def counted(elements: Iterable[ET.Element]) -> Iterator[ET.Element]:
        for element in elements:
            steps.append(1)
            yield element

    monkeypatch.setattr(not_read, "ticked", counted)

    def taken(root: ET.Element, *read: ET.Element) -> int:
        steps.clear()
        not_read._holding(root, list(read))
        return len(steps)

    root = ET.fromstring("<a>" + "<b><c/><c/><c/></b>" * 500 + "</a>")
    every = 1 + 500 * 4
    assert taken(root, root[-1][-1]) == every
    assert taken(root, root[0], root[250][1], root[-1][-1]) == every
    assert taken(root, root[0]) == 2
    assert taken(root, root) == 1
