"""No two VRRP instances of a RouterOS output share a name.

RouterOS writes a VRRP group as an interface of its own, in
``/interface vrrp``, and puts the virtual address on that interface
by its NAME (``/ip address add ... interface=<name>``).  The renderer
named every instance ``vrrp<vrid>``, so two groups with the same id
on two interfaces -- one id for each VLAN, the commonest layout there
is -- were written as two instances of one name, with both virtual
addresses on that name.  An EOS config of ``vrrp 1`` on two VLAN
interfaces came out so, in a job that said ``completed``, and nothing
in its validation said a word of it.  Read back, the output held one
group, on the second VLAN, with both addresses: the first group was
gone, and its address had moved.

The first group of an id keeps ``vrrp<vrid>``, so an output with one
group of each id is as it was; a later group of the same id takes
``vrrp<vrid>-<parent>``, then ``-2``, ``-3``.  A name is free where no
instance has it and no interface of the tree does.  The renderer
refuses a tree whose names it has chosen badly (``RenderError``), and
each check below is handed the defect it is for.

The output is read twice: with the RouterOS parser, which is the
parser that took two instances of one name for one group, and as
TEXT, by a reader of this module's own.  The parent of a virtual
address is found by the parent's own address, not by its name, so the
tests do not rest on what the port translator calls a VLAN interface.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs.base import RenderError
from netcanon.migration.codecs.mikrotik_routeros import render as ros_render
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_HEADER = "# 2026-12-24 00:00:00 by RouterOS 7.16\n"

#: ``vrrp 1`` on two VLAN interfaces, from EOS.
_EOS_TWO_PARENTS = """\
hostname leaf1
!
vlan 10
!
vlan 20
!
interface Vlan10
   ip address 198.51.100.2/24
   vrrp 1 ipv4 198.51.100.1
!
interface Vlan20
   ip address 203.0.113.2/24
   vrrp 1 ipv4 203.0.113.1
!
"""

#: The same, from RouterOS, with instance names of the operator's own.
_ROS_TWO_PARENTS = _HEADER + """\
/interface vlan
add interface=ether1 name=vlan10 vlan-id=10
add interface=ether1 name=vlan20 vlan-id=20
/interface vrrp
add interface=vlan10 name=vrrp-a vrid=1 version=2
add interface=vlan20 name=vrrp-b vrid=1 version=2
/ip address
add address=198.51.100.2/24 interface=vlan10
add address=198.51.100.1/24 interface=vrrp-a
add address=203.0.113.2/24 interface=vlan20
add address=203.0.113.1/24 interface=vrrp-b
"""

#: Two instances of one id on ONE interface: version 2 for IPv4,
#: version 3 for IPv6.  Whether a router takes the pair is not
#: established here; that the two keep apart is.
_ROS_ONE_PARENT = _HEADER + """\
/interface ethernet
set [ find default-name=ether1 ] name=ether1
/interface vrrp
add interface=ether1 name=vrrp10 vrid=10 priority=110 version=2
add interface=ether1 name=vrrp10v6 vrid=10 priority=110 version=3 v3-protocol=ipv6
/ip address
add address=192.0.2.2/24 interface=ether1
add address=192.0.2.1/24 interface=vrrp10
/ipv6 address
add address=2001:db8::2/64 interface=ether1
add address=2001:db8::1/64 interface=vrrp10v6
"""

#: An interface of the config is already called ``vrrp1``.
_ROS_NAME_OF_AN_INTERFACE = _HEADER + """\
/interface bridge
add name=vrrp1
/interface vrrp
add interface=ether1 name=gw vrid=1 version=2
/ip address
add address=192.0.2.9/24 interface=vrrp1
add address=198.51.100.2/24 interface=ether1
add address=198.51.100.1/24 interface=gw
"""

#: One group: written as it always was.
_EOS_ONE_GROUP = """\
hostname leaf1
!
vlan 10
!
interface Vlan10
   ip address 198.51.100.2/24
   vrrp 5 ipv4 198.51.100.1
!
"""

_PAIR = re.compile(r'([\w-]+)=("(?:\\.|[^"\\])*"|\S+)')


def _value(word: str) -> str:
    if word.startswith('"') and word.endswith('"'):
        return re.sub(r"\\(.)", r"\1", word[1:-1])
    return word


def _text(rendered: str) -> tuple[list[str], dict[str, str], dict[str, list[str]]]:
    """What the output's TEXT says: the name of every VRRP instance in
    the order written, the parent of each, and the addresses written
    on every interface, each by the name it is written on."""
    names: list[str] = []
    parent: dict[str, str] = {}
    addresses: dict[str, list[str]] = {}
    section = ""
    for line in rendered.splitlines():
        if line.startswith("/"):
            section = line.strip()
            continue
        if not line.startswith("add "):
            continue
        pairs = {key: _value(value) for key, value in _PAIR.findall(line)}
        if section == "/interface vrrp":
            names.append(pairs["name"])
            parent[pairs["name"]] = pairs["interface"]
        elif section in ("/ip address", "/ipv6 address"):
            addresses.setdefault(pairs["interface"], []).append(pairs["address"].split("/")[0])
    return names, parent, addresses


def _by_text(rendered: str) -> list[tuple[str, list[str]]]:
    """Every group the text holds, as (parent, its virtual addresses):
    the parent is named by an address of its own."""
    names, parent, addresses = _text(rendered)
    assert len(names) == len(set(names)), f"two instances share a name: {names}"

    def known_by(name: str) -> str:
        return min(addresses.get(name, ["(none)"]))

    return sorted((known_by(parent[name]), sorted(addresses.get(name, []))) for name in names)


def _by_parser(rendered: str) -> list[tuple[str, int, list[str]]]:
    """Every group the RouterOS parser reads back, as (parent, id,
    virtual addresses), the parent named by an address of its own."""
    tree = get_codec("mikrotik_routeros").parse(rendered)
    found = []
    for iface in tree.interfaces:
        own = sorted([a.ip for a in iface.ipv4_addresses] + [a.ip for a in iface.ipv6_addresses])
        for group in iface.vrrp_groups:
            found.append((own[0] if own else "(none)", group.group_id,
                          sorted([*group.virtual_ips, *group.virtual_ipv6s])))
    return sorted(found)


def _rendered(source: str, text: str) -> str:
    job = run_plan_with_checked_names(get_codec(source), get_codec("mikrotik_routeros"), text)
    assert job.error is None, job.error
    assert isinstance(job.rendered, str)
    return job.rendered


class TestTwoGroupsOfOneId:
    """Each group comes back on its own parent with its own address."""

    @pytest.mark.parametrize(("source", "text"), [
        ("arista_eos", _EOS_TWO_PARENTS),
        ("mikrotik_routeros", _ROS_TWO_PARENTS),
    ], ids=["from-eos", "from-routeros"])
    def test_on_two_parents(self, source: str, text: str) -> None:
        rendered = _rendered(source, text)
        assert _by_parser(rendered) == [
            ("198.51.100.2", 1, ["198.51.100.1"]),
            ("203.0.113.2", 1, ["203.0.113.1"]),
        ]
        assert _by_text(rendered) == [
            ("198.51.100.2", ["198.51.100.1"]),
            ("203.0.113.2", ["203.0.113.1"]),
        ]

    def test_on_one_parent(self) -> None:
        rendered = _rendered("mikrotik_routeros", _ROS_ONE_PARENT)
        assert _by_parser(rendered) == [
            ("192.0.2.2", 10, ["192.0.2.1"]),
            ("192.0.2.2", 10, ["2001:db8::1"]),
        ]
        assert _by_text(rendered) == [
            ("192.0.2.2", ["192.0.2.1"]),
            ("192.0.2.2", ["2001:db8::1"]),
        ]

    def test_the_first_keeps_its_name_and_the_second_takes_its_parents(self) -> None:
        names, parent, _ = _text(_rendered("mikrotik_routeros", _ROS_TWO_PARENTS))
        assert names == ["vrrp1", f"vrrp1-{parent[names[1]]}"]


class TestOneGroup:
    def test_is_written_as_it_was(self) -> None:
        names, _, _ = _text(_rendered("arista_eos", _EOS_ONE_GROUP))
        assert names == ["vrrp5"]


class TestTheNameOfAnInterface:
    def test_is_not_given_to_an_instance(self) -> None:
        rendered = _rendered("mikrotik_routeros", _ROS_NAME_OF_AN_INTERFACE)
        names, _, addresses = _text(rendered)
        assert names and "vrrp1" not in names
        assert addresses["vrrp1"] == ["192.0.2.9"]
        assert _by_parser(rendered) == [("198.51.100.2", 1, ["198.51.100.1"])]


class TestTheChooser:
    @pytest.mark.parametrize(("taken", "expected"), [
        (set(), "vrrp1"),
        ({"vrrp1"}, "vrrp1-vlan10"),
        ({"vrrp1", "vrrp1-vlan10"}, "vrrp1-vlan10-2"),
        ({"vrrp1", "vrrp1-vlan10", "vrrp1-vlan10-2"}, "vrrp1-vlan10-3"),
        ({"vrrp1-vlan10"}, "vrrp1"),
    ])
    def test_takes_the_first_free_name(self, taken: set[str], expected: str) -> None:
        assert ros_render._vrrp_instance_name(1, "vlan10", taken) == expected

    def test_asks_each_name_once_in_a_render(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Many groups of one id on one interface cost one look each,
        not one for every group before them: a pasted config can hold
        thousands, and nothing counts VRRP groups."""
        many = 300
        # Each group has an address of its own: equal groups are one.
        text = _HEADER + "/interface vrrp\n" + "".join(
            f"add interface=ether1 name=g{n} vrid=1 version=2\n" for n in range(many)
        ) + "/ip address\n" + "".join(
            f"add address=10.1.{n // 250}.{n % 250 + 1}/16 interface=g{n}\n" for n in range(many)
        )
        asked = [0]

        class Counted:
            def __init__(self, names: set[str]) -> None:
                self.names = names

            def __contains__(self, name: object) -> bool:
                asked[0] += 1
                return name in self.names

        real = ros_render._vrrp_instance_name
        monkeypatch.setattr(
            ros_render, "_vrrp_instance_name",
            lambda vrid, parent, taken, numbers=None: real(vrid, parent, Counted(taken), numbers),
        )
        codec = get_codec("mikrotik_routeros")
        names, _, _ = _text(codec.render(codec.parse(text)))
        assert len(names) == len(set(names)) == many
        assert asked[0] <= 3 * many


class TestTheRendererRefusesABadChoice:
    """With the chooser broken, the render is refused, and the refusal
    names no interface."""

    @pytest.mark.parametrize("chosen", ["vrrp1", "vlan10"], ids=["another-instance", "an-interface"])
    def test_a_name_that_is_taken(self, monkeypatch: pytest.MonkeyPatch, chosen: str) -> None:
        monkeypatch.setattr(ros_render, "_vrrp_instance_name", lambda *args: chosen)
        codec = get_codec("mikrotik_routeros")
        tree = codec.parse(_ROS_TWO_PARENTS)
        with pytest.raises(RenderError) as refused:
            codec.render(tree)
        message = str(refused.value)
        assert "VRRP group 1" in message
        assert "vlan10" not in message
        assert "vlan20" not in message
