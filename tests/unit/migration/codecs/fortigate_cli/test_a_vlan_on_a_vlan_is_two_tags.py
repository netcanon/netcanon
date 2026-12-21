"""A FortiOS VLAN interface on a VLAN interface of one 802.1Q tag on a
port is a sub-interface of that port with two 802.1Q tags.

Fortinet, "QinQ 802.1Q in 802.1Q" (FortiOS Administration Guide): an
interface ``set vlan-protocol 8021q`` / ``set vlanid 100`` on ``port5``,
and on it one ``set interface "vlan-8021q"`` / ``set vlanid 200`` --
"supported for FortiGate VM models".  ``vlan-protocol`` is ``8021q``
where the edit does not state it (FortiOS CLI reference, ``config
system interface``).  On a hardware FortiGate an NPU before the NP8
does not offload it, and its traffic needs ``auto-asic-offload
disable`` on the policies (Fortinet technical tip 200376): the output
says so in a comment line.  It holds no job: the output is the
source's, and a policy is no part of what a job writes.

The parser left such an interface out with a row, as a form not
established.  Now it is typed as its port, ``dot1q_vlan`` the outer
interface's tag and ``dot1q_inner_vlan`` its own, on the PORT -- the
tree every parser that reads such a unit makes of it -- and the
renderer writes it back on the VLAN interface of its port and outer
tag.  Up to 0.8.2 the renderer wrote a unit of two tags as a VLAN
interface of its outer tag alone; after that it left it out under a
comment line.

What each line means is typed here by hand, and each output is read
as TEXT as well as with the parser; the cross-codec reading is in
``tests/unit/migration/test_a_tag_statement_is_read_whole.py``.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
)
from netcanon.migration.codecs import get_codec
from netcanon.migration.codecs.fortigate_cli import parse as fortios_parse
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

FGT = get_codec("fortigate_cli")


def _config(*edits: str) -> str:
    return (
        'config system global\n    set hostname "fw"\nend\n'
        "config system interface\n"
        '    edit "port5"\n        set vdom "root"\n        set type physical\n    next\n'
        + "".join(edits)
        + "end\n"
    )


# Fortinet's example, as the guide prints it, with an address on each.
_OUTER = (
    '    edit "vlan-8021q"\n        set vdom "root"\n'
    "        set ip 198.51.100.1 255.255.255.192\n"
    '        set interface "port5"\n        set vlan-protocol 8021q\n'
    "        set vlanid 100\n    next\n"
)
_INNER = (
    '    edit "vlan-qinq8021q"\n        set vdom "root"\n'
    "        set ip 198.51.100.65 255.255.255.192\n"
    '        set interface "vlan-8021q"\n        set vlanid 200\n    next\n'
)
TEXT = _config(_OUTER, _INNER)


def _tags(tree: CanonicalIntent) -> dict[str, tuple]:
    return {
        i.name: (i.interface_type, i.vlan_parent, i.dot1q_vlan, i.dot1q_inner_vlan)
        for i in tree.interfaces if i.name != "port5"
    }


#: What each edit states, typed by hand.
EXPECTED = {
    "vlan-8021q": ("ianaift:ethernetCsmacd", "port5", 100, None),
    "vlan-qinq8021q": ("ianaift:ethernetCsmacd", "port5", 100, 200),
}


def test_the_second_tag_is_an_inner_tag_on_the_port() -> None:
    tree = FGT.parse(TEXT)
    assert _tags(tree) == EXPECTED
    # Two sub-interfaces make no VLAN.
    assert tree.vlans == []
    assert tree.dropped_tier3_sections == []
    inner = next(i for i in tree.interfaces if i.name == "vlan-qinq8021q")
    assert [a.ip for a in inner.ipv4_addresses] == ["198.51.100.65"]


def test_an_outer_that_states_no_protocol_is_802_1q() -> None:
    text = _config(_OUTER.replace("        set vlan-protocol 8021q\n", ""), _INNER)
    assert _tags(FGT.parse(text)) == EXPECTED


def test_the_check_sees_the_inner_interface_left_out(monkeypatch) -> None:
    """With the pass gone, the inner interface is left out again."""
    monkeypatch.setattr(fortios_parse, "_a_vlan_on_a_vlan_is_two_tags", lambda *_a: None)
    assert "vlan-qinq8021q" not in _tags(FGT.parse(TEXT))


def test_the_order_of_the_edits_decides_nothing() -> None:
    assert _tags(FGT.parse(_config(_INNER, _OUTER))) == EXPECTED


def test_an_aggregate_carries_two_tags_too() -> None:
    text = _config(
        '    edit "agg1"\n        set vdom "root"\n        set type aggregate\n'
        '        set member "port7" "port8"\n    next\n',
        _OUTER.replace('set interface "port5"', 'set interface "agg1"'),
        _INNER,
    )
    assert _tags(FGT.parse(text))["vlan-qinq8021q"] == (
        "ianaift:ieee8023adLag", "agg1", 100, 200,
    )


def _rows(text: str) -> list[str]:
    return FGT.parse(text).dropped_tier3_sections


def _left_out(text: str) -> set[str]:
    return {"vlan-8021q", "vlan-qinq8021q"} - set(_tags(FGT.parse(text)))


def test_an_802_1ad_outer_is_left_out_with_what_rides_on_it() -> None:
    text = _config(_OUTER.replace("vlan-protocol 8021q", "vlan-protocol 8021ad"), _INNER)
    assert _left_out(text) == {"vlan-8021q", "vlan-qinq8021q"}
    assert any(r.startswith("config system interface edit vlan-8021q: set vlan-protocol 8021ad")
               for r in _rows(text))


def test_an_802_1ad_inner_is_left_out_and_its_outer_kept() -> None:
    text = _config(_OUTER, _INNER.replace(
        "        set vlanid 200\n", "        set vlan-protocol 8021ad\n        set vlanid 200\n",
    ))
    assert _left_out(text) == {"vlan-qinq8021q"}


def test_a_third_tag_is_left_out() -> None:
    third = (
        '    edit "third"\n        set vdom "root"\n'
        '        set interface "vlan-qinq8021q"\n        set vlanid 300\n    next\n'
    )
    for order in ((_OUTER, _INNER, third), (third, _INNER, _OUTER)):
        tree = FGT.parse(_config(*order))
        assert _tags(tree) == EXPECTED
        assert any(r.startswith("config system interface edit third: set interface")
                   for r in tree.dropped_tier3_sections)


def test_an_inner_tag_that_is_no_vlan_id_is_left_out() -> None:
    text = _config(_OUTER, _INNER.replace("set vlanid 200", "set vlanid 4095"))
    assert _left_out(text) == {"vlan-qinq8021q"}


# --- written back ----------------------------------------------------------

_EDIT = re.compile(r'^    edit "([^"]*)"$')
_SET = re.compile(r"^        set (\S+) (.*)$")


def _edits(text: str) -> dict[str, dict[str, str]]:
    """name -> {setting: value} of ``config system interface``, read by
    hand, and the order the edits are written in (``"#"``)."""
    edits: dict[str, dict[str, str]] = {}
    name = None
    inside = False
    for line in text.splitlines():
        if line in ("config system interface", "end"):
            inside, name = line != "end", None
            continue
        m = _EDIT.match(line) if inside else None
        if m:
            name = m[1]
            edits[name] = {"#": str(len(edits))}
            continue
        s = _SET.match(line) if name is not None else None
        if s:
            edits[name].setdefault(s[1], s[2].strip('"'))
    return edits


def _vlan_lines(edits: dict[str, dict[str, str]], name: str) -> tuple:
    edit = edits[name]
    return edit.get("interface"), edit.get("vlanid"), edit.get("vlan-protocol")


def test_it_is_written_back_as_it_was() -> None:
    rendered = FGT.render(FGT.parse(TEXT))
    edits = _edits(rendered)
    assert _vlan_lines(edits, "vlan-8021q") == ("port5", "100", None)
    assert _vlan_lines(edits, "vlan-qinq8021q") == ("vlan-8021q", "200", None)
    # The interface it rides on is written before it.
    assert int(edits["vlan-8021q"]["#"]) < int(edits["vlan-qinq8021q"]["#"])
    assert _tags(FGT.parse(rendered)) == EXPECTED
    # The interface of the outer tag is the source's own: no other is made.
    assert "the outer tag" not in rendered


def test_the_offload_is_said() -> None:
    rendered = FGT.render(FGT.parse(TEXT))
    said = [line.strip() for line in rendered.splitlines() if "auto-asic-offload" in line]
    assert said == [
        '# two 802.1Q tags (100 on "port5", then 200): Fortinet documents '
        "802.1Q in 802.1Q for FortiGate VM models; where the NPU of a "
        "hardware FortiGate does not offload it, set auto-asic-offload "
        "disable on the policies that use it"
    ]


def test_the_note_holds_no_job() -> None:
    """The output is the source's: a job from FortiOS to FortiOS says
    ``completed``, and its warnings say nothing of the offload."""
    job = run_plan_with_checked_names(FGT, FGT, TEXT, port_rename_map={})
    assert job.status == MigrationJobStatus.completed, (job.error, job.warnings)
    assert not [w for w in job.warnings if "offload" in w]


def _unit(name: str, port: str, outer: int, inner: int | None, ip: str) -> CanonicalInterface:
    return CanonicalInterface(
        name=name, interface_type="ianaift:ethernetCsmacd", vlan_parent=port,
        dot1q_vlan=outer, dot1q_inner_vlan=inner,
        ipv4_addresses=[CanonicalIPv4Address(ip=ip, prefix_length=24)],
    )


def _port(name: str) -> CanonicalInterface:
    return CanonicalInterface(name=name, interface_type="ianaift:ethernetCsmacd")


def test_where_the_tree_has_no_interface_of_the_outer_tag_one_is_written() -> None:
    rendered = FGT.render(CanonicalIntent(interfaces=[
        _port("port2"), _unit("port2.215", "port2", 2234, 15, "192.0.2.1"),
    ]))
    edits = _edits(rendered)
    assert _vlan_lines(edits, "port2.2234") == ("port2", "2234", "8021q")
    assert _vlan_lines(edits, "port2.215") == ("port2.2234", "15", None)
    assert int(edits["port2.2234"]["#"]) < int(edits["port2.215"]["#"])
    assert "port2.2234: the outer tag 2234 of port2.215" in rendered
    back = {i.name: (i.dot1q_vlan, i.dot1q_inner_vlan) for i in FGT.parse(rendered).interfaces}
    assert back["port2.215"] == (2234, 15)
    assert back["port2.2234"] == (2234, None)


def test_two_units_of_one_outer_tag_ride_on_one_interface() -> None:
    edits = _edits(FGT.render(CanonicalIntent(interfaces=[
        _port("port2"),
        _unit("port2.215", "port2", 2234, 15, "192.0.2.1"),
        _unit("port2.227", "port2", 2234, 27, "198.51.100.1"),
    ])))
    assert [n for n, e in edits.items() if e.get("vlanid") == "2234"] == ["port2.2234"]
    assert edits["port2.215"]["interface"] == edits["port2.227"]["interface"] == "port2.2234"


def test_a_unit_of_one_tag_of_the_outer_tag_carries_it() -> None:
    """The tree's own sub-interface of the outer tag on the port is the
    one the unit rides on, wherever it is in the tree."""
    edits = _edits(FGT.render(CanonicalIntent(interfaces=[
        _port("port2"),
        _unit("port2.215", "port2", 2234, 15, "192.0.2.1"),
        _unit("provider", "port2", 2234, None, "203.0.113.1"),
    ])))
    assert [n for n, e in edits.items() if e.get("vlanid") == "2234"] == ["provider"]
    assert edits["port2.215"]["interface"] == "provider"


def test_a_name_an_interface_has_is_not_taken_for_the_outer_interface() -> None:
    edits = _edits(FGT.render(CanonicalIntent(interfaces=[
        _port("port2"),
        _unit("port2.2234", "port2", 99, None, "203.0.113.1"),
        _unit("port2.215", "port2", 2234, 15, "192.0.2.1"),
    ])))
    assert _vlan_lines(edits, "port2.2234") == ("port2", "99", None)
    assert edits["port2.215"]["interface"] == "port2.2234_2"
    assert _vlan_lines(edits, "port2.2234_2") == ("port2", "2234", "8021q")


def test_with_no_interface_to_ride_on_it_is_left_out_and_said() -> None:
    """A unit whose name gives no port, in an output with no interface:
    written as a VLAN interface of its inner tag alone, it would be read
    back as that VLAN's."""
    rendered = FGT.render(CanonicalIntent(interfaces=[
        _unit("customer", "", 2234, 15, "192.0.2.1"),
    ]))
    assert "192.0.2.1" not in rendered
    assert "set vlanid 15" not in rendered
    assert (
        "# interface customer (inner tag 15) -- review: two 802.1Q tags "
        "(2234, then 15) whose name gives no port"
    ) in rendered
