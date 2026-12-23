"""A line indented under an OS10 ``vrrp-group`` is the group's, never the
interface's.

The parser reads a group's statements by their words, since the corpus
prints them both deeper than the ``vrrp-group`` line and at its own
indent.  Up to 0.8.2 a word the group does not take closed the group and
the interface's readers took the line: a ``shutdown`` indented under a
group shut the port on every target, a ``description`` there replaced the
interface's, and every line under a ``vrrp-ipv6-group`` went to the
interface, in jobs that said nothing.

Whether OS10's VRRP mode takes ``shutdown`` is not established (the
words the parser takes are the user guide's for that mode, and
``shutdown`` is not among them).  A running-config prints only lines the
device took, so a group with ``shutdown`` under it is read as not in
force: it is left out and said, since a live gateway on the target would
be the worse error.  ``no shutdown`` there and any other word are said
in a row, and the group stays open.  A line at the indent of the
``vrrp-group`` line is the interface's, as before.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.canonical.intent import CanonicalInterface
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_HEAD = (
    "! Version 10.5.4.3\n!\nhostname r1\n!\n"
    "interface vlan20\n no shutdown\n description uplink\n"
    " ip address 192.0.2.2/24\n !\n"
)

_LEFT_OUT = (
    "disabled: interface vlan20 vrrp-group 5 (a VRRP instance the source "
    "holds disabled, so it backs up no address; not translated)"
)
_NO_SHUTDOWN = "vrrp no shutdown: vlan20 group 5 -- the statement is not translated"
_ANOTHER = "vrrp another statement: vlan20 group 5 -- the statement is not translated"
_IPV6 = "vrrp ipv6 group: vlan20 group 6 -- the IPv6 group is not translated"


def _config(*lines: str, head: str = _HEAD) -> str:
    """*head*, then each of *lines* as it stands, then the stanza's end."""
    return head + "".join(f"{line}\n" for line in lines) + "!\n"


def _read(text: str) -> tuple[CanonicalInterface, list[str]]:
    tree = get_codec("dell_os10").parse(text)
    (vlan,) = [iface for iface in tree.interfaces if iface.name == "vlan20"]
    return vlan, tree.dropped_tier3_sections


def _groups(vlan: CanonicalInterface) -> list[tuple[int, int, list[str]]]:
    return [(g.group_id, g.priority, g.virtual_ips) for g in vlan.vrrp_groups]


def _without_groups(vlan: CanonicalInterface) -> dict:
    return vlan.model_dump(exclude={"vrrp_groups"})


class TestAShutdownUnderAGroup:
    @pytest.mark.parametrize("lines", [
        ("  shutdown", "  virtual-address 192.0.2.1", "  priority 150"),
        ("  virtual-address 192.0.2.1", "  shutdown", "  priority 150"),
        ("  virtual-address 192.0.2.1", "  priority 150", "  shutdown"),
        ("   shutdown", "  virtual-address 192.0.2.1"),
    ])
    def test_the_group_is_left_out_and_said(self, lines: tuple[str, ...]) -> None:
        vlan, rows = _read(_config(" vrrp-group 5", *lines))
        assert (vlan.enabled, vlan.description, _groups(vlan)) == (True, "uplink", [])
        assert rows == [_LEFT_OUT]
        assert is_left_out_row(rows[0])

    def test_only_that_group_is_left_out(self) -> None:
        vlan, rows = _read(_config(
            " vrrp-group 5", "  virtual-address 192.0.2.1", "  shutdown", " !",
            " vrrp-group 6", "  virtual-address 192.0.2.6", "  priority 90",
        ))
        assert (vlan.enabled, _groups(vlan)) == (True, [(6, 90, ["192.0.2.6"])])
        assert rows == [_LEFT_OUT]

    def test_a_port_the_interface_shuts_stays_shut(self) -> None:
        vlan, rows = _read(_config(
            " shutdown", " vrrp-group 5", "  virtual-address 192.0.2.1", "  shutdown",
        ))
        assert (vlan.enabled, _groups(vlan), rows) == (False, [], [_LEFT_OUT])

    def test_a_shutdown_with_more_words_is_another_statement(self) -> None:
        vlan, rows = _read(_config(" vrrp-group 5", "  virtual-address 192.0.2.1", "  shutdown now"))
        assert (vlan.enabled, _groups(vlan), rows) == (True, [(5, 100, ["192.0.2.1"])], [_ANOTHER])

    @pytest.mark.parametrize("target", list_public_codecs())
    def test_every_target_writes_what_the_config_without_the_group_gives(
        self, target: str,
    ) -> None:
        """The oracle is the config with the group taken out by hand: no
        port shut, no gateway, nothing else changed."""
        os10, codec = get_codec("dell_os10"), get_codec(target)
        held = _config(" vrrp-group 5", "  virtual-address 192.0.2.1", "  shutdown", "  priority 150")
        job = run_plan_with_checked_names(os10, codec, held, port_rename_map={})
        bare = run_plan_with_checked_names(os10, codec, _config(), port_rename_map={})
        assert job.rendered == bare.rendered
        assert not re.search(r"192\.0\.2\.1(?!\d)", job.rendered)
        for iface in codec.parse(job.rendered).interfaces:
            if any(a.ip == "192.0.2.2" for a in iface.ipv4_addresses):
                assert iface.enabled, (target, iface.name)


class TestNoShutdownUnderAGroup:
    def test_the_group_is_kept_and_the_line_said(self) -> None:
        vlan, rows = _read(_config(" vrrp-group 5", "  virtual-address 192.0.2.1", "  no shutdown"))
        assert (vlan.enabled, _groups(vlan), rows) == (True, [(5, 100, ["192.0.2.1"])], [_NO_SHUTDOWN])

    def test_it_does_not_bring_a_shut_port_up(self) -> None:
        vlan, rows = _read(_config(
            " shutdown", " vrrp-group 5", "  no shutdown", "  virtual-address 192.0.2.1",
        ))
        assert (vlan.enabled, _groups(vlan), rows) == (False, [(5, 100, ["192.0.2.1"])], [_NO_SHUTDOWN])


class TestAnotherWordUnderAGroup:
    @pytest.mark.parametrize("line", [
        "description other",
        "ip address 198.51.100.1/24",
        "switchport access vlan 30",
        "mtu 9000",
        "no description",
    ])
    def test_the_interface_is_as_without_it(self, line: str) -> None:
        """Whatever the word, the interface reads as the config without
        the line, the group reads its statements after it, and a row
        says the line."""
        group = (" vrrp-group 5", "  virtual-address 192.0.2.1")
        vlan, rows = _read(_config(*group, f"  {line}", "  priority 150"))
        alone, alone_rows = _read(_config(*group, "  priority 150"))
        assert _without_groups(vlan) == _without_groups(alone)
        assert _groups(vlan) == _groups(alone) == [(5, 150, ["192.0.2.1"])]
        assert (rows, alone_rows) == ([_ANOTHER], [])


class TestUnderAnIPv6Group:
    def test_what_is_under_it_is_said_by_its_row(self) -> None:
        vlan, rows = _read(_config(
            " vrrp-group 5", "  virtual-address 192.0.2.1", " !",
            " vrrp-ipv6-group 6", "  virtual-address fe80::1", "  shutdown",
            "  description other", "  priority 120",
        ))
        assert (vlan.enabled, vlan.description) == (True, "uplink")
        assert (_groups(vlan), rows) == ([(5, 100, ["192.0.2.1"])], [_IPV6])

    def test_under_a_group_whose_number_is_not_read(self) -> None:
        vlan, rows = _read(_config(" vrrp-group 5000", "  shutdown", "  description other"))
        assert (vlan.enabled, vlan.description, _groups(vlan)) == (True, "uplink", [])
        assert rows == ["vrrp a group number above 4095: vlan20 -- the statement is not read"]


class TestTheIndentOfTheGroupLine:
    def test_a_shutdown_at_it_is_the_interfaces(self) -> None:
        vlan, rows = _read(_config(" vrrp-group 5", "  virtual-address 192.0.2.1", " shutdown"))
        assert (vlan.enabled, _groups(vlan), rows) == (False, [(5, 100, ["192.0.2.1"])], [])

    def test_the_group_ends_at_a_line_of_the_interface(self) -> None:
        """Deeper lines, then the interface's own statement at the
        interface's indent: the group ends there, and a word of the group
        after it is the group's no longer."""
        vlan, rows = _read(_config(
            " vrrp-group 5", "  virtual-address 192.0.2.1", "  description other",
            "  priority 150", " description back", " priority 90",
        ))
        assert (vlan.description, _groups(vlan), rows) == ("back", [(5, 150, ["192.0.2.1"])], [_ANOTHER])

    def test_the_groups_words_at_its_own_indent_are_read(self) -> None:
        """Four inputs print a group's statements at the indent of its
        ``vrrp-group`` line."""
        vlan, rows = _read(_config(" vrrp-group 5", " virtual-address 192.0.2.1", " priority 150"))
        assert (vlan.enabled, _groups(vlan), rows) == (True, [(5, 150, ["192.0.2.1"])], [])


class TestAHeaderOpensItsOwnBlock:
    def test_a_deeper_vrrp_group_line_opens_that_group(self) -> None:
        """A ``vrrp-group`` line indented under another group is not a
        line of the open group: its word says what it is.  What each
        group states, and each row, stays with its own group."""
        vlan, rows = _read(_config(
            " vrrp-group 5", "  virtual-address 192.0.2.1", "  track 10",
            "  vrrp-group 6", "   virtual-address 192.0.2.6", "   priority 90",
            "   description other",
        ))
        assert _groups(vlan) == [(5, 100, ["192.0.2.1"]), (6, 90, ["192.0.2.6"])]
        assert rows == [
            "vrrp track: vlan20 group 5 -- the priority tracking is not translated",
            "vrrp another statement: vlan20 group 6 -- the statement is not translated",
        ]
