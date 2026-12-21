"""A VRRP group tracks an interface: never an object's number, never an
address.

An IOS-XE VRRP group tracks an OBJECT (``vrrp 1 track 100``), which a
global ``track 100 interface <name> line-protocol`` line defines (Cisco,
"VRRPv3 Object Tracking").  Up to 0.8.2 the parser read the object's
NUMBER as the name of a tracked interface, and every renderer wrote it
as one: ``track interface 100`` on Junos, in a job that said
``completed``.  A FortiOS group's ``set vrdst`` names the destinations
whose route the group watches (Fortinet, "Using a Second Destination IP
(VRDST)"), which are addresses; the parser read the first as a tracked
interface, and it went the same way.

What is checked here, onto every public codec:

* the OUTPUT, as text: no line that tracks something carries the
  source's object number, and a FortiOS destination address is in no
  output at all;
* the output read back with the TARGET's parser: whatever a group
  tracks is the interface that holds the tracked port's address --
  found by its address, not by asking the translator what it called
  the port -- and the targets that read a tracked interface back are a
  set pinned by hand and compared for equality with what is measured,
  so that one that starts or stops carrying tracking fails until the
  pin says so.

Each check is handed the defect it is for, at the end.
"""

from __future__ import annotations

import functools

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalVRRPGroup,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

PUBLIC = list_public_codecs()

#: The tracked port's address: how its interface is found in an output.
TRACKED_ADDRESS = "198.51.100.1"

#: An IOS-XE group that tracks an interface through object 100 and an IP
#: SLA through object 200 -- the second is no interface, and is left out.
IOS = (
    "hostname r1\n!\n"
    "track 100 interface GigabitEthernet0/0/1 line-protocol\n"
    "track 200 ip sla 5 reachability\n!\n"
    "interface GigabitEthernet0/0/0\n"
    " ip address 192.0.2.2 255.255.255.0\n"
    " vrrp 1 ip 192.0.2.1\n"
    " vrrp 1 track 100 decrement 20\n"
    " vrrp 1 track 200\n!\n"
    "interface GigabitEthernet0/0/1\n"
    f" ip address {TRACKED_ADDRESS} 255.255.255.0\n!\nend\n"
)

#: The source's object numbers: no output line that tracks may hold one.
OBJECT_NUMBERS = frozenset({"100", "200"})

#: A FortiOS group that watches the route to a destination.
DESTINATION = "203.0.113.7"
FGT = (
    'config system global\n    set hostname "fw1"\nend\n'
    "config system interface\n"
    '    edit "port1"\n'
    "        set ip 192.0.2.2 255.255.255.0\n"
    "        config vrrp\n"
    "            edit 1\n"
    "                set vrip 192.0.2.1\n"
    "                set priority 110\n"
    f"                set vrdst {DESTINATION}\n"
    "            next\n"
    "        end\n"
    "    next\n"
    "end\n"
)

#: The targets whose output, read back with their own parser, tracks an
#: interface.  Typed by hand: the rest write no tracking (and declare
#: it), or write no VRRP group at all.  The IOS-XE NETCONF codec writes
#: OpenConfig's ``interface-tracking`` with no decrement (``lossy``).
TRACKS_BACK = frozenset({"arista_eos", "cisco_iosxe", "cisco_iosxe_cli", "juniper_junos"})


@functools.cache
def _job(source: str, text: str, target: str):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


def _numbers_in_track_lines(text: str, numbers: frozenset[str]) -> list[str]:
    """The lines that track something and hold one of ``numbers`` as a
    word of their own."""
    found = []
    for line in text.splitlines():
        words = line.replace(";", " ").split()
        if not any("track" in w.lower() or w == "vrdst" for w in words):
            continue
        if numbers & set(words):
            found.append(line.strip())
    return found


def _tracked_not_the_holder(tree: CanonicalIntent, address: str) -> list[str]:
    """Each tracked name of ``tree`` that is not the interface holding
    ``address``."""
    holders = {
        iface.name for iface in tree.interfaces
        if any(a.ip == address for a in iface.ipv4_addresses)
    }
    return [
        name
        for iface in tree.interfaces for group in iface.vrrp_groups
        for name in group.track_interfaces if name not in holders
    ]


def _tracks(tree: CanonicalIntent) -> bool:
    return any(g.track_interfaces for i in tree.interfaces for g in i.vrrp_groups)


class TestAnObjectIsReadForItsInterface:
    def test_the_tree(self) -> None:
        tree = get_codec("cisco_iosxe_cli").parse(IOS)
        (group,) = tree.interfaces[0].vrrp_groups
        assert group.track_interfaces == ["GigabitEthernet0/0/1"]
        (row,) = [r for r in tree.dropped_tier3_sections if r.startswith("vrrp track")]
        assert "GigabitEthernet0/0/0 vrrp 1 track 200" in row
        assert "track 100" not in row

    @pytest.mark.parametrize("target", PUBLIC)
    def test_no_line_tracks_an_objects_number(self, target: str) -> None:
        job = _job("cisco_iosxe_cli", IOS, target)
        assert _numbers_in_track_lines(job.rendered or "", OBJECT_NUMBERS) == []

    @pytest.mark.parametrize("target", PUBLIC)
    def test_what_is_tracked_is_the_tracked_ports_interface(self, target: str) -> None:
        job = _job("cisco_iosxe_cli", IOS, target)
        back = get_codec(target).parse(job.rendered or "")
        assert _tracked_not_the_holder(back, TRACKED_ADDRESS) == []

    def test_the_targets_that_carry_it(self) -> None:
        carried = {
            target for target in PUBLIC
            if _tracks(get_codec(target).parse(_job("cisco_iosxe_cli", IOS, target).rendered or ""))
        }
        assert carried == TRACKS_BACK


class TestADestinationIsNoInterface:
    def test_the_tree(self) -> None:
        tree = get_codec("fortigate_cli").parse(FGT)
        (group,) = tree.interfaces[0].vrrp_groups
        assert group.track_interfaces == []
        (row,) = [r for r in tree.dropped_tier3_sections if "set vrdst" in r]
        assert "port1 vrrp 1" in row
        assert DESTINATION not in " ".join(tree.dropped_tier3_sections)

    @pytest.mark.parametrize("target", PUBLIC)
    def test_the_address_is_in_no_output(self, target: str) -> None:
        job = _job("fortigate_cli", FGT, target)
        assert DESTINATION not in (job.rendered or "")
        back = get_codec(target).parse(job.rendered or "")
        assert not _tracks(back)


# ---------------------------------------------------------------------------
# Each check, handed what it is for
# ---------------------------------------------------------------------------


class TestTheChecksSeeTheDefect:
    def test_an_objects_number_in_a_track_line(self) -> None:
        # What the Junos renderer wrote up to 0.8.2.
        junos = (
            "set interfaces ge-0/0/0 unit 0 family inet address 192.0.2.2/24 "
            "vrrp-group 1 track interface 100\n"
        )
        assert _numbers_in_track_lines(junos, OBJECT_NUMBERS) == [junos.strip()]
        # And what the FortiOS renderer wrote of a destination.
        assert _numbers_in_track_lines(
            f"                set vrdst {DESTINATION}\n", frozenset({DESTINATION}),
        ) == [f"set vrdst {DESTINATION}"]
        # A number elsewhere on a line that tracks nothing is not one.
        assert _numbers_in_track_lines(" vrrp 1 priority 100\n", OBJECT_NUMBERS) == []

    def test_a_tracked_name_that_is_not_the_holder(self) -> None:
        tree = CanonicalIntent(interfaces=[
            CanonicalInterface(
                name="ge-0/0/0",
                vrrp_groups=[CanonicalVRRPGroup(group_id=1, track_interfaces=["100"])],
            ),
            CanonicalInterface(
                name="ge-0/0/1",
                ipv4_addresses=[CanonicalIPv4Address(ip=TRACKED_ADDRESS, prefix_length=24)],
            ),
        ])
        assert _tracked_not_the_holder(tree, TRACKED_ADDRESS) == ["100"]
        assert _tracks(tree)
