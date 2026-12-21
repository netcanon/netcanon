"""A VRRP group's tracking decrement is held, and written where a target has a form for it.

A group that tracks an interface lowers its priority by an amount when
the interface goes down: ``vrrp <id> track <object> [decrement <n>]`` on
IOS-XE (the object a ``track <object> interface <name> line-protocol``
line; 10 where that VRRPv2 line states none, Cisco's default), ``track
<object> decrement <n>`` in a VRRPv3 block, ``track interface <name>
priority-cost <n>`` under a Junos ``vrrp-group`` or ``vrrp-inet6-group``,
and ``vrrp <id> tracked-object <object> decrement <n>`` on EOS, the object
an interface's line protocol.  The amount can decide which router is
master.  Up to 0.8.2 the tree held which interface a group tracks and not
by how much: every target wrote the tracking with its own default, and a
row said so.  Now the tree holds it (``track_decrements``), the IOS-XE
CLI, Junos and EOS renderers write it, and every other target's matrix
says it is not written -- the IOS-XE NETCONF codec's among them, which
writes it only where a group's tracked interfaces share one (OpenConfig
holds one a group; ``codecs/cisco_iosxe/test_vrrp.py``).  What each
parser holds and each line are typed by hand.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs.cisco_iosxe_cli import parse as iosxe_parse
from netcanon.migration.codecs.juniper_junos import render as junos_render
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

PATH = "/interfaces/interface/vrrp-groups/group/track-decrements"

IOS = (
    "track 1 interface GigabitEthernet2 line-protocol\n"
    "track 2 interface GigabitEthernet3 line-protocol\n"
    "interface GigabitEthernet1\n"
    " ip address 192.0.2.2 255.255.255.0\n"
    " vrrp 10 ip 192.0.2.1\n"
    " vrrp 10 track 1 decrement 20\n"
    " vrrp 10 track 2\n"
    " vrrp 11 ip 192.0.2.5\n"
    " vrrp 11 track 2 decrement 255\n"
    " vrrp 12 ip 192.0.2.6\n"
    " vrrp 12 track 9 decrement 30\n"
    "!\n"
)

#: Group 10 tracks object 1 by 20 and object 2 by Cisco's default of
#: 10; group 11 tracks object 2 by 255; group 12's object 9 is defined
#: nowhere, so it tracks nothing, and its decrement goes with it.
IOS_HELD = {
    ("GigabitEthernet1", 10): {"GigabitEthernet2": 20, "GigabitEthernet3": 10},
    ("GigabitEthernet1", 11): {"GigabitEthernet3": 255},
    ("GigabitEthernet1", 12): {},
}

IOS_V3 = (
    "fhrp version vrrp v3\n"
    "track 1 interface GigabitEthernet2 line-protocol\n"
    "track 2 interface GigabitEthernet3 line-protocol\n"
    "interface GigabitEthernet1\n"
    " ip address 192.0.2.2 255.255.255.0\n"
    " vrrp 10 address-family ipv4\n"
    "  address 192.0.2.1 primary\n"
    "  track 1 decrement 25\n"
    "  track 2\n"
    " exit-vrrp\n"
    "!\n"
)

#: Cisco gives no default for a VRRPv3 ``track``, so none is filled in.
IOS_V3_HELD = {("GigabitEthernet1", 10): {"GigabitEthernet2": 25}}

_A = "set interfaces ge-0/0/0 unit 0 family inet address 192.0.2.2/24 vrrp-group 10"
_B = "set interfaces ge-0/0/0 unit 5 family inet address 198.51.100.2/24 vrrp-group 3"
_C = "set interfaces ge-0/0/0 unit 0 family inet6 address 2001:db8::2/64 vrrp-inet6-group 7"
_D = "set interfaces irb unit 100 family inet address 203.0.113.2/24 vrrp-group 4"
JUNOS = "\n".join([
    "set interfaces ge-0/0/1 unit 0 family inet address 10.0.1.1/24",
    "set interfaces ge-0/0/2 unit 0 family inet address 10.0.2.1/24",
    "set interfaces ge-0/0/3 unit 0 family inet address 10.0.3.1/24",
    f"{_A} virtual-address 192.0.2.1",
    f"{_A} track interface ge-0/0/1 priority-cost 20",
    f"{_B} virtual-address 198.51.100.1",
    f"{_B} track interface ge-0/0/2",
    f"{_C} virtual-inet6-address 2001:db8::1",
    f"{_C} virtual-link-local-address fe80::7",
    f"{_C} track interface ge-0/0/1 priority-cost 15",
    f"{_D} virtual-address 203.0.113.1",
    f"{_D} track interface ge-0/0/3 priority-cost 40",
    "set vlans v100 vlan-id 100",
    "set vlans v100 l3-interface irb.100",
]) + "\n"

#: The unit-5 group tracks by no cost: Junos gives none.
JUNOS_HELD = {
    ("ge-0/0/0", 10): {"ge-0/0/1": 20},
    ("ge-0/0/0", 7): {"ge-0/0/1": 15},
    ("ge-0/0/0.5", 3): {},
    ("irb.100", 4): {"ge-0/0/3": 40},
}

EOS = (
    "track T1 interface Ethernet1 line-protocol\n"
    "interface Ethernet1\n"
    "   no switchport\n"
    "   ip address 10.0.1.1/24\n"
    "interface Ethernet2\n"
    "   no switchport\n"
    "   ip address 10.0.2.1/24\n"
    "interface Vlan30\n"
    "   ip address 10.0.30.1/24\n"
    "   vrrp 10 ipv4 10.0.30.254\n"
    "   vrrp 10 tracked-object T1 decrement 20\n"
    "   vrrp 10 track Ethernet2 decrement 30\n"
    "!\n"
)

EOS_HELD = {("Vlan30", 10): {"Ethernet1": 20, "Ethernet2": 30}}

#: The targets whose renderers write a decrement.
WRITERS = ("cisco_iosxe_cli", "juniper_junos", "arista_eos")

#: Each writer's line for a group's tracked interface with a decrement,
#: for a group id and an amount.  IOS-XE has the line of version 2, and
#: that of a version 3 block, which an IPv6 group makes every group.
LINE = {
    "cisco_iosxe_cli": (
        r"^ vrrp {gid} track \d+ decrement {cost}$"
        r"|^ vrrp {gid} address-family ipv[46]\n(?:  .*\n)*?  track \d+ decrement {cost}$"
    ),
    "juniper_junos": r"vrrp-(?:inet6-)?group {gid} track interface \S+ priority-cost {cost}$",
    "arista_eos": r"^   vrrp {gid} tracked-object TRACK\d+ decrement {cost}$",
}


def _held(codec: str, text: str) -> dict[tuple[str, int], dict[str, int]]:
    tree = get_codec(codec).parse(text)
    return {
        (iface.name, group.group_id): group.track_decrements
        for iface in tree.interfaces for group in iface.vrrp_groups
    }


def _costs(codec: str, text: str, unstated: int | None = None) -> dict[int, list[int]]:
    """Each group's decrements, by its id alone, as amounts: the names
    of the interfaces are the target's.  With *unstated*, a tracked
    interface that has no decrement has that one."""
    tree = get_codec(codec).parse(text)
    out: dict[int, list[int]] = {}
    for iface in tree.interfaces:
        for group in iface.vrrp_groups:
            values = out.setdefault(group.group_id, [])
            values.extend(group.track_decrements.values())
            if unstated is not None:
                values.extend(
                    unstated for name in group.track_interfaces
                    if name not in group.track_decrements
                )
    return {gid: sorted(values) for gid, values in out.items() if values}


class TestTheParsers:
    @pytest.mark.parametrize(("codec", "text", "held"), [
        ("cisco_iosxe_cli", IOS, IOS_HELD),
        ("cisco_iosxe_cli", IOS_V3, IOS_V3_HELD),
        ("juniper_junos", JUNOS, JUNOS_HELD),
        ("arista_eos", EOS, EOS_HELD),
    ], ids=["ios-xe", "ios-xe-vrrpv3", "junos", "eos"])
    def test_each_group_holds_its_decrements(
        self, codec: str, text: str, held: dict,
    ) -> None:
        assert _held(codec, text) == held
        rows = get_codec(codec).parse(text).dropped_tier3_sections
        assert not [r for r in rows if "decrement" in r or "priority-cost" in r]

    @pytest.mark.parametrize("amount", ["0", "256", "0020"])
    def test_an_ios_xe_decrement_outside_1_through_255_is_said(self, amount: str) -> None:
        text = IOS.replace("decrement 20", f"decrement {amount}")
        assert _held("cisco_iosxe_cli", text)[("GigabitEthernet1", 10)] == {
            "GigabitEthernet3": 10,
        }
        rows = get_codec("cisco_iosxe_cli").parse(text).dropped_tier3_sections
        assert [r for r in rows if "decrement" in r] == [
            "interface vrrp track ... decrement: 1 group(s) (GigabitEthernet1 "
            "vrrp 10) track by a decrement that is not 1 through 255: what is "
            "tracked is translated, the decrement is not",
        ]


class TestTheWriters:
    @pytest.mark.parametrize("target", WRITERS)
    @pytest.mark.parametrize(("source", "text"), [
        ("cisco_iosxe_cli", IOS),
        ("juniper_junos", JUNOS),
        ("arista_eos", EOS),
    ], ids=["ios-xe", "junos", "eos"])
    def test_the_output_holds_the_decrements(
        self, source: str, text: str, target: str,
    ) -> None:
        job = run_plan_with_checked_names(
            get_codec(source), get_codec(target), text, port_rename_map={},
        )
        # An IOS-XE line of version 2 has a default the device (and the
        # parser) gives a tracked interface written with none; a block
        # of version 3, which the IPv6 group of the Junos text asks for,
        # has none Cisco states.
        version_3 = "fhrp version vrrp v3\n" in job.rendered
        assert version_3 is ((source, target) == ("juniper_junos", "cisco_iosxe_cli"))
        expected = _costs(
            source, text, 10 if target == "cisco_iosxe_cli" and not version_3 else None,
        )
        if target == "juniper_junos":
            # Junos takes at most 254, and writes a larger one with no
            # cost: a review line says so.
            expected = {
                gid: [c for c in costs if c <= 254] for gid, costs in expected.items()
            }
            expected = {gid: costs for gid, costs in expected.items() if costs}
        if target == "arista_eos":
            # EOS takes at most 254 and tracks by no interface without
            # one, so 254 is what a larger one is written as.
            expected = {
                gid: [min(c, 254) for c in costs] for gid, costs in expected.items()
            }
        assert _costs(target, job.rendered) == expected
        for gid, costs in _costs(source, text).items():
            for cost in (c for c in costs if target == "cisco_iosxe_cli" or c <= 254):
                assert re.search(
                    LINE[target].format(gid=gid, cost=cost), job.rendered, re.MULTILINE,
                ), (source, target, gid, cost)
        assert PATH not in [p.path for p in job.validation.lossy_paths]
        assert PATH not in [p.path for p in job.validation.unsupported_paths]

    @pytest.mark.parametrize(("target", "review", "written"), [
        ("juniper_junos", "# review: vrrp group 11 tracks ", " priority-cost"),
        ("arista_eos", "   ! review: vrrp 11 tracks ", "vrrp 11 tracked-object TRACK2 decrement 254"),
    ])
    def test_a_decrement_past_254_is_said(
        self, target: str, review: str, written: str,
    ) -> None:
        job = run_plan_with_checked_names(
            get_codec("cisco_iosxe_cli"), get_codec(target), IOS, port_rename_map={},
        )
        (line,) = [x for x in job.rendered.splitlines() if x.startswith(review)]
        assert "by a decrement of 255" in line
        tracking = "\n".join(
            x for x in job.rendered.splitlines()
            if "track" in x and "review" not in x
        )
        assert "255" not in tracking
        assert written in tracking


class TestTheOthers:
    @pytest.mark.parametrize(
        "target", sorted(set(list_public_codecs()) - set(WRITERS)),
    )
    def test_the_report_says_the_decrement_is_not_written(self, target: str) -> None:
        job = run_plan_with_checked_names(
            get_codec("cisco_iosxe_cli"), get_codec(target), IOS, port_rename_map={},
        )
        said = [p.path for p in job.validation.lossy_paths] + [
            p.path for p in job.validation.unsupported_paths
        ]
        assert PATH in said, target


class TestTheChecksCanFail:
    def test_a_parser_that_holds_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        resolve = iosxe_parse._tracked_objects_resolved
        monkeypatch.setattr(
            iosxe_parse, "_tracked_objects_resolved",
            lambda raw, interfaces, decremented=None: resolve(raw, interfaces),
        )
        with pytest.raises(AssertionError):
            TestTheParsers().test_each_group_holds_its_decrements(
                "cisco_iosxe_cli", IOS, IOS_HELD,
            )

    def test_a_renderer_that_writes_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(junos_render, "_LARGEST_PRIORITY_COST", 0)
        with pytest.raises(AssertionError):
            TestTheWriters().test_the_output_holds_the_decrements(
                "cisco_iosxe_cli", IOS, "juniper_junos",
            )
