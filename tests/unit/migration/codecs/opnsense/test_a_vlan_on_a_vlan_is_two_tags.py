"""An OPNsense VLAN device on a VLAN device of one 802.1Q tag on a port
is a sub-interface of that port with two 802.1Q tags.

OPNsense's manual ("Other interfaces"): "802.1ad, also known as QinQ,
is supported via the VLAN configuration", where "you would stack a vlan
on top of a vlan".  Which Ethertype the outer device sends is its
``<proto>`` (``Vlan.xml``: blank, ``802.1q`` or ``802.1ad``), and a
blank one on a device another rides on is sent as 802.1ad
(``interfaces.inc``, ``interfaces_vlan_configure``).  So the device
another rides on is two 802.1Q tags only where it states
``<proto>802.1q</proto>``; otherwise it is left out with a row, as it
was.

The parser read the inner device as a VLAN interface of one tag: an
SVI of the inner tag, and a VLAN no port carried.  Now it is typed as
its port, ``dot1q_vlan`` the outer tag and ``dot1q_inner_vlan`` its
own, on the PORT -- the tree every parser that reads such a unit makes
of it -- and the renderer writes it back on the device of its port and
outer tag, which says ``802.1q``.  Up to 0.8.2 the renderer wrote a
unit of two tags as a device of its outer tag alone; after that it
left it out under a review comment.

What each element means is typed here by hand; the cross-codec reading
of the output, as XML, is in ``tests/unit/migration/
test_a_tag_statement_is_read_whole.py``.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
)
from netcanon.migration.codecs import get_codec
from netcanon.migration.codecs.opnsense import parse as opnsense_parse

pytestmark = pytest.mark.unit

OPN = get_codec("opnsense")


def _config(vlans: str, extra: str = "") -> str:
    return (
        '<?xml version="1.0"?>\n<opnsense>\n'
        "  <system><hostname>fw</hostname></system>\n"
        "  <interfaces>\n"
        "    <lan><if>igb1</if><enable>1</enable>"
        "<ipaddr>192.0.2.1</ipaddr><subnet>26</subnet></lan>\n"
        "    <opt1><if>vlan0.100</if><enable>1</enable>"
        "<ipaddr>198.51.100.1</ipaddr><subnet>26</subnet></opt1>\n"
        "    <opt2><if>qinq0.100.200</if><enable>1</enable>"
        "<ipaddr>198.51.100.65</ipaddr><subnet>26</subnet></opt2>\n"
        "  </interfaces>\n"
        f"  <vlans>\n{vlans}  </vlans>\n{extra}"
        "</opnsense>\n"
    )


_OUTER = (
    "    <vlan><if>igb1</if><tag>100</tag><pcp>0</pcp><proto>802.1q</proto>"
    "<descr>provider</descr><vlanif>vlan0.100</vlanif></vlan>\n"
)
_INNER = (
    "    <vlan><if>vlan0.100</if><tag>200</tag><pcp>0</pcp><proto/>"
    "<descr>customer</descr><vlanif>qinq0.100.200</vlanif></vlan>\n"
)
TEXT = _config(_OUTER + _INNER)


def _tags(tree: CanonicalIntent) -> dict[str, tuple]:
    return {
        i.name: (i.interface_type, i.vlan_parent, i.dot1q_vlan, i.dot1q_inner_vlan)
        for i in tree.interfaces if i.name != "igb1"
    }


#: What each element states, typed by hand.
EXPECTED = {
    "vlan0.100": ("ianaift:ethernetCsmacd", "igb1", 100, None),
    "qinq0.100.200": ("ianaift:ethernetCsmacd", "igb1", 100, 200),
}


def test_the_second_tag_is_an_inner_tag_on_the_port() -> None:
    tree = OPN.parse(TEXT)
    assert _tags(tree) == EXPECTED
    # Two sub-interfaces make no VLAN.
    assert tree.vlans == []
    assert tree.dropped_tier3_sections == []
    inner = next(i for i in tree.interfaces if i.name == "qinq0.100.200")
    assert inner.description == "customer"
    assert [a.ip for a in inner.ipv4_addresses] == ["198.51.100.65"]


def test_the_check_sees_the_inner_device_read_as_one_tag(monkeypatch) -> None:
    """With the pass gone, the inner device is a VLAN interface of its
    own tag again, an SVI of VLAN 200."""
    monkeypatch.setattr(opnsense_parse, "_outer_devices", lambda entries: {})
    tree = OPN.parse(TEXT)
    assert _tags(tree)["qinq0.100.200"] != EXPECTED["qinq0.100.200"]


def test_the_order_of_the_elements_decides_nothing() -> None:
    assert _tags(OPN.parse(_config(_INNER + _OUTER))) == EXPECTED


def test_a_lagg_carries_two_tags_too() -> None:
    text = _config(
        _OUTER.replace("<if>igb1</if>", "<if>lagg0</if>") + _INNER,
        "  <laggs><lagg><laggif>lagg0</laggif><members>igb2,igb3</members>"
        "<proto>lacp</proto></lagg></laggs>\n",
    )
    assert _tags(OPN.parse(text))["qinq0.100.200"] == (
        "ianaift:ieee8023adLag", "lagg0", 100, 200,
    )


def _rows(text: str) -> list[str]:
    return OPN.parse(text).dropped_tier3_sections


def _left_out(text: str) -> set[str]:
    tree = OPN.parse(text)
    return {"vlan0.100", "qinq0.100.200"} - {i.name for i in tree.interfaces}


def test_a_blank_proto_on_the_outer_is_802_1ad_and_left_out() -> None:
    text = _config(_OUTER.replace("<proto>802.1q</proto>", "<proto/>") + _INNER)
    assert _left_out(text) == {"vlan0.100", "qinq0.100.200"}
    assert any("vlan0.100: an 802.1ad (QinQ) tag" in row for row in _rows(text))


def test_an_802_1ad_inner_is_left_out_and_its_outer_kept() -> None:
    text = _config(_OUTER + _INNER.replace("<proto/>", "<proto>802.1ad</proto>"))
    assert _left_out(text) == {"qinq0.100.200"}
    assert any("qinq0.100.200: an 802.1ad (QinQ) tag" in row for row in _rows(text))


def test_a_third_tag_is_left_out() -> None:
    third = (
        "    <vlan><if>qinq0.100.200</if><tag>300</tag><pcp>0</pcp>"
        "<proto>802.1q</proto><vlanif>qinq0.100.200.300</vlanif></vlan>\n"
    )
    text = _config(_OUTER + _INNER.replace("<proto/>", "<proto>802.1q</proto>") + third)
    tree = OPN.parse(text)
    assert _tags(tree) == EXPECTED
    assert any(
        "qinq0.100.200.300: rides on qinq0.100.200, which is not one 802.1Q tag"
        in row for row in tree.dropped_tier3_sections
    )


def test_a_device_on_a_bridges_vlan_is_left_out() -> None:
    text = _config(
        _OUTER.replace("<if>igb1</if>", "<if>bridge0</if>") + _INNER,
        "  <bridges><bridged><bridgeif>bridge0</bridgeif>"
        "<members>igb2,igb3</members></bridged></bridges>\n",
    )
    tree = OPN.parse(text)
    assert "qinq0.100.200" not in {i.name for i in tree.interfaces}
    assert any("qinq0.100.200: rides on vlan0.100" in row for row in tree.dropped_tier3_sections)


# --- written back ----------------------------------------------------------


def _devices(xml: str) -> dict[str, tuple[str, str, str]]:
    """vlanif -> (if, tag, proto), read from the XML by hand."""
    root = ET.fromstring(xml)
    return {
        v.findtext("vlanif"): (v.findtext("if"), v.findtext("tag"), v.findtext("proto") or "")
        for v in root.findall("vlans/vlan")
    }


def test_it_is_written_back_as_it_was() -> None:
    rendered = OPN.render(OPN.parse(TEXT))
    assert _devices(rendered) == {
        "vlan0.100": ("igb1", "100", "802.1q"),
        "qinq0.100.200": ("vlan0.100", "200", ""),
    }
    # The device it rides on is written before it.
    assert rendered.index("<vlanif>vlan0.100<") < rendered.index("<vlanif>qinq0.100.200<")
    assert _tags(OPN.parse(rendered)) == EXPECTED
    # The device of the outer tag is the source's own: no other is made.
    assert "the outer tag" not in rendered


def _unit(name: str, port: str, outer: int, inner: int | None, ip: str) -> CanonicalInterface:
    return CanonicalInterface(
        name=name, interface_type="ianaift:ethernetCsmacd", vlan_parent=port,
        dot1q_vlan=outer, dot1q_inner_vlan=inner,
        ipv4_addresses=[CanonicalIPv4Address(ip=ip, prefix_length=24)],
    )


def test_where_the_tree_has_no_device_of_the_outer_tag_one_is_written() -> None:
    tree = CanonicalIntent(interfaces=[
        CanonicalInterface(name="igb1", interface_type="ianaift:ethernetCsmacd"),
        _unit("igb1.215", "igb1", 2234, 15, "192.0.2.1"),
    ])
    rendered = OPN.render(tree)
    assert _devices(rendered) == {
        "igb1_vlan2234": ("igb1", "2234", "802.1q"),
        "igb1.215": ("igb1_vlan2234", "15", ""),
    }
    assert "igb1_vlan2234: the outer tag 2234 of igb1.215" in rendered
    back = {i.name: (i.dot1q_vlan, i.dot1q_inner_vlan) for i in OPN.parse(rendered).interfaces}
    assert back["igb1.215"] == (2234, 15)
    assert back["igb1_vlan2234"] == (2234, None)


def test_two_units_of_one_outer_tag_ride_on_one_device() -> None:
    tree = CanonicalIntent(interfaces=[
        CanonicalInterface(name="igb1", interface_type="ianaift:ethernetCsmacd"),
        _unit("igb1.215", "igb1", 2234, 15, "192.0.2.1"),
        _unit("igb1.227", "igb1", 2234, 27, "198.51.100.1"),
    ])
    devices = _devices(OPN.render(tree))
    assert [d for d in devices.values() if d[1] == "2234"] == [("igb1", "2234", "802.1q")]
    assert devices["igb1.215"][0] == devices["igb1.227"][0] == "igb1_vlan2234"


def test_a_name_an_interface_has_is_not_taken_for_the_outer_device() -> None:
    tree = CanonicalIntent(interfaces=[
        CanonicalInterface(name="igb1", interface_type="ianaift:ethernetCsmacd"),
        _unit("igb1_vlan2234", "igb1", 99, None, "203.0.113.1"),
        _unit("igb1.215", "igb1", 2234, 15, "192.0.2.1"),
    ])
    devices = _devices(OPN.render(tree))
    assert devices["igb1_vlan2234"] == ("igb1", "99", "")
    assert devices["igb1.215"][0] == "igb1_vlan2234_2"
    assert devices["igb1_vlan2234_2"] == ("igb1", "2234", "802.1q")
