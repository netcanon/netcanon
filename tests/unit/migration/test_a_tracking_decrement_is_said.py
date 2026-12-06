"""A VRRP group's tracking decrement, which the tree does not hold, is said.

A group that tracks an interface lowers its priority by an amount when
the interface goes down: ``vrrp <id> track <object> decrement <n>`` on
IOS-XE (the object a ``track <object> interface <name> line-protocol``
line), ``track interface <name> priority-cost <n>`` under a Junos
``vrrp-group`` or ``vrrp-inet6-group``.  The amount can decide which
router is master.  The tree records which interface a group tracks and
not by how much, so a target writes the tracking with its own default.
The EOS parser said so in a row; up to 0.8.1 the IOS-XE CLI and Junos
parsers read the interface and dropped the amount with nothing said.
Now each names the groups in a row of the job.  The rows are typed by
hand.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.cisco_iosxe_cli import parse as iosxe_parse
from netcanon.migration.codecs.juniper_junos import parse as junos_parse
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

IOS = (
    "track 1 interface GigabitEthernet2 line-protocol\n"
    "track 2 interface GigabitEthernet3 line-protocol\n"
    "interface GigabitEthernet1\n"
    " ip address 192.0.2.2 255.255.255.0\n"
    " vrrp 10 ip 192.0.2.1\n"
    " vrrp 10 track 1 decrement 20\n"
    " vrrp 10 track 2\n"
    " vrrp 11 ip 192.0.2.5\n"
    " vrrp 11 track 2\n"
    " vrrp 12 ip 192.0.2.6\n"
    " vrrp 12 track 9 decrement 30\n"
    "!\n"
)

#: Group 10 tracks object 1 by a decrement; group 11 tracks object 2 by
#: none; group 12's object 9 is defined nowhere, which a row of its own
#: says, so its decrement is not said again.
IOS_ROW = (
    "interface vrrp track ... decrement: 1 group(s) (GigabitEthernet1 vrrp "
    "10) track by a decrement the tree does not hold: what is tracked is "
    "translated, the decrement is not"
)

_A = "set interfaces ge-0/0/0 unit 0 family inet address 192.0.2.2/24 vrrp-group 10"
_B = "set interfaces ge-0/0/0 unit 5 family inet address 198.51.100.2/24 vrrp-group 3"
_C = "set interfaces ge-0/0/0 unit 0 family inet6 address 2001:db8::2/64 vrrp-inet6-group 7"
_D = "set interfaces irb unit 100 family inet address 203.0.113.2/24 vrrp-group 4"
JUNOS = "\n".join([
    f"{_A} virtual-address 192.0.2.1",
    f"{_A} track interface ge-0/0/1 priority-cost 20",
    f"{_B} virtual-address 198.51.100.1",
    f"{_B} track interface ge-0/0/2",
    f"{_C} virtual-inet6-address 2001:db8::1",
    f"{_C} track interface ge-0/0/1 priority-cost 15",
    f"{_D} virtual-address 203.0.113.1",
    f"{_D} track interface ge-0/0/3 priority-cost 40",
]) + "\n"

#: The unit-5 group tracks by no cost, and is not named.
JUNOS_ROW = (
    "interfaces ge-0/0/0 vrrp-group 10, ge-0/0/0 vrrp-inet6-group 7, "
    "irb.100 vrrp-group 4: a track interface priority-cost -- the tree "
    "holds what a group tracks and not by how much, so the interface is "
    "tracked and the cost is not translated"
)


def _tracked(codec: str, text: str) -> dict[tuple[str, int], list[str]]:
    tree = get_codec(codec).parse(text)
    return {
        (iface.name, group.group_id): group.track_interfaces
        for iface in tree.interfaces for group in iface.vrrp_groups
    }


class TestTheParsers:
    def test_ios_xe(self) -> None:
        rows = get_codec("cisco_iosxe_cli").parse(IOS).dropped_tier3_sections
        assert [r for r in rows if "decrement" in r] == [IOS_ROW]
        assert _tracked("cisco_iosxe_cli", IOS) == {
            ("GigabitEthernet1", 10): ["GigabitEthernet2", "GigabitEthernet3"],
            ("GigabitEthernet1", 11): ["GigabitEthernet3"],
            ("GigabitEthernet1", 12): [],
        }

    def test_junos(self) -> None:
        rows = get_codec("juniper_junos").parse(JUNOS).dropped_tier3_sections
        assert [r for r in rows if "priority-cost" in r] == [JUNOS_ROW]
        tracked = _tracked("juniper_junos", JUNOS)
        assert tracked[("ge-0/0/0", 10)] == tracked[("ge-0/0/0", 7)] == ["ge-0/0/1"]
        assert tracked[("ge-0/0/0.5", 3)] == ["ge-0/0/2"]

    @pytest.mark.parametrize("codec", ["cisco_iosxe_cli", "juniper_junos"])
    def test_no_decrement_no_row(self, codec: str) -> None:
        text = {
            "cisco_iosxe_cli": IOS.replace(" decrement 20", "").replace(" decrement 30", ""),
            "juniper_junos": JUNOS.replace(" priority-cost 20", "")
            .replace(" priority-cost 15", "").replace(" priority-cost 40", ""),
        }[codec]
        rows = get_codec(codec).parse(text).dropped_tier3_sections
        assert not [r for r in rows if "decrement" in r or "priority-cost" in r]

    def test_a_row_names_a_few_groups_and_counts_them(self) -> None:
        stanzas = "".join(
            f"interface GigabitEthernet1.{n}\n"
            f" encapsulation dot1Q {n}\n"
            f" ip address 10.{n}.0.2 255.255.255.0\n"
            f" vrrp 1 ip 10.{n}.0.1\n"
            " vrrp 1 track 1 decrement 20\n!\n"
            for n in range(1, 21)
        )
        text = "track 1 interface GigabitEthernet2 line-protocol\n" + stanzas
        (row,) = [
            r for r in get_codec("cisco_iosxe_cli").parse(text).dropped_tier3_sections
            if "decrement" in r
        ]
        assert row.startswith("interface vrrp track ... decrement: 20 group(s) (")
        assert " more) " in row
        assert row.count("vrrp 1") < 20


class TestThroughThePipeline:
    @pytest.mark.parametrize("target", list_public_codecs())
    @pytest.mark.parametrize(("source", "text", "row"), [
        ("cisco_iosxe_cli", IOS, IOS_ROW),
        ("juniper_junos", JUNOS, JUNOS_ROW),
    ])
    def test_the_job_says_it(self, source: str, text: str, row: str, target: str) -> None:
        job = run_plan_with_checked_names(
            get_codec(source), get_codec(target), text, port_rename_map={},
        )
        assert row in job.dropped_tier3_sections, (source, target)


class TestTheChecksCanFail:
    def test_an_ios_xe_parser_that_says_nothing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        resolve = iosxe_parse._tracked_objects_resolved
        monkeypatch.setattr(
            iosxe_parse, "_tracked_objects_resolved",
            lambda raw, interfaces, decremented=None: resolve(raw, interfaces),
        )
        with pytest.raises(AssertionError):
            TestTheParsers().test_ios_xe()

    def test_a_junos_parser_that_says_nothing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(junos_parse, "_say_a_priority_cost", lambda *_: None)
        with pytest.raises(AssertionError):
            TestTheParsers().test_junos()
