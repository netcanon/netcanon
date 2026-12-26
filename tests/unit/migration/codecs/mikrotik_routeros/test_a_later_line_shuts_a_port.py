"""An interface is shut on the target where the last line of the text
shuts it.

An export states ``disabled=yes`` on the interface's own line.  A typed
text says it further down (``disable ether5``), and such a line was passed
over: the port came out open, in a job that said nothing.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

TEXT = (
    "# 2026-01-01 00:00:00 by RouterOS 7.14\n/system identity\nset name=r1\n"
    "/interface bridge\nadd name=br\n"
    "/interface ethernet\nset [ find default-name=ether1 ] name=wan\n"
    "set [ find default-name=ether2 ] comment=lan\n"
    "/interface vlan\nadd interface=ether2 name=v10 vlan-id=10\n"
    "/interface bonding\nadd name=bond1 slaves=ether3,ether4\n"
    "/interface gre\nadd name=gre1 remote-address=192.0.2.9\n"
    "/interface vrrp\nadd interface=ether2 name=vr1 vrid=1\n"
    "/ip address\nadd address=192.0.2.2/24 interface=wan\n"
    "add address=198.51.100.2/24 interface=ether2\nadd address=198.51.100.1/32 interface=vr1\n"
)
MAY_BE = "later line(s) may shut a port"


def _read(lines: str, text: str = TEXT) -> tuple[set[str], list[str]]:
    """The interfaces that are shut, and the rows of ``/interface``."""
    tree = get_codec("mikrotik_routeros").parse(text + lines + "\n")
    return (
        {i.default_name or i.name for i in tree.interfaces if not i.enabled},
        [row for row in tree.dropped_tier3_sections if "/interface" in row],
    )


ETH = "/interface ethernet\n"


@pytest.mark.parametrize(("lines", "shut"), [
    (ETH + "disable wan", {"ether1"}),
    (ETH + "disable ether1", {"ether1"}),
    (ETH + "set wan disabled=yes", {"ether1"}),
    (ETH + "set ether2 disabled=yes mtu=1500", {"ether2"}),
    (ETH + "set numbers=wan,ether2 disabled=yes", {"ether1", "ether2"}),
    (ETH + 'disable "wan"', {"ether1"}),
    (ETH + "dis wan", {"ether1"}),
    (ETH + "disable [ find name=wan ]", {"ether1"}),
    (ETH + "disable [find where default-name=ether1]", {"ether1"}),
    (ETH + "set [ find default-name=ether2 ] disabled=yes", {"ether2"}),
    (ETH + "disable ether3", {"ether3"}),
    ("/interface ethernet disable wan", {"ether1"}),
    ("/interface ethernet disable wan; disable ether2", {"ether1", "ether2"}),
    ("/interface disable wan", {"ether1"}),
    ("/interface\ndisable br,bond1\nset gre1 disabled=yes", {"br", "bond1", "gre1"}),
    ("/interface vlan\ndisable v10", {"v10"}),
    ("/interface bridge\ndisable br", {"br"}),
    ("/interface bonding\nset bond1 disabled=yes", {"bond1"}),
    ("/interface gre\ndisable [ find ]", {"gre1"}),
    ("/interface gre\nremove gre1", {"gre1"}),
    ("/interface gre\nremove gre1\nenable gre1", {"gre1"}),
    ("/interface gre\nremove gre1\nadd name=gre1 remote-address=192.0.2.8", set()),
    # the last line stands
    (ETH + "disable wan\nenable wan", set()),
    (ETH + "enable wan\ndisable wan", {"ether1"}),
    (ETH + "disable wan\nset [ find default-name=ether1 ] disabled=no", set()),
    (ETH + "disable [ find ]\nenable ether2", {"ether1", "ether3", "ether4"}),
    # a menu of one kind reaches that kind
    ("/interface vlan\ndisable wan", set()),
    # nothing of the state
    (ETH + "set wan comment=disabled", set()),
    (ETH + 'set wan comment="to disable" disable-running-check=yes', set()),
    (ETH + "print", set()),
    # a port no other line names
    (ETH + "disable ether5", {"ether5"}),
    ("/interface set sfp-sfpplus1 disabled=yes", {"sfp-sfpplus1"}),
    (ETH + "disable ether5\nenable ether5", set()),
])
def test_the_last_line_shuts_it(lines: str, shut: set[str]) -> None:
    assert _read(lines) == (shut, [])


@pytest.mark.parametrize("line", [
    "disable 3", "set 0 disabled=yes", "disable [ find name~\"eth\" ]",
    "disable [ find comment=lan ]", "disable foo", "disable Wan", "disable $port",
    "Disable wan", "set wan Disabled=yes", "set wan disab=yes",
    "set wan disabled=$x", ":foreach i in=[ find ] do={ disable $i }", "remove foo",
])
def test_a_line_that_may_shut_a_port_is_said(line: str) -> None:
    shut, rows = _read(ETH + line)
    assert shut == set()
    assert len(rows) == 1 and f"1 {MAY_BE}" in rows[0]
    assert "check the ports before you connect them" in rows[0]
    assert "foo" not in rows[0] and "wan" not in rows[0]


@pytest.mark.parametrize("line", [
    "enable 3", "set 0 disabled=no", "enable foo", "Enable wan", "set 0 comment=x",
    "Set wan disabled=no", "Set wan comment=x",
])
def test_a_line_that_shuts_nothing_is_not_said(line: str) -> None:
    assert _read(ETH + line) == (set(), [])


def test_the_lines_are_counted() -> None:
    _, rows = _read(ETH + "disable 1\ndisable 2\nenable 3\ndisable wan")
    assert len(rows) == 1 and f"2 {MAY_BE}" in rows[0]


@pytest.mark.parametrize("name", ["ether2", "lan"])
def test_a_port_under_two_names_is_shut_under_both(name: str) -> None:
    """``set ether2 name=lan`` makes two interfaces of one port."""
    more = ETH + "set ether2 name=lan\n/ip address\nadd address=203.0.113.1/24 interface=lan\n"
    assert _read(more + ETH + f"disable {name}") == ({"ether2", "lan"}, [])


@pytest.mark.parametrize("rename", ["set 1 name=lan", "Set ether2 name=lan"])
def test_a_port_whose_other_name_is_not_known_is_said(rename: str) -> None:
    more = ETH + rename + "\n/ip address\nadd address=203.0.113.1/24 interface=lan\n"
    _, rows = _read(more + ETH + "disable lan")
    assert len(rows) == 1 and MAY_BE in rows[0]


def test_two_ports_that_changed_names() -> None:
    swap = ETH + (
        "set [ find default-name=ether6 ] name=x\nset [ find default-name=ether7 ] name=ether6\n"
        "set [ find default-name=ether6 ] name=ether7\ndisable ether6"
    )
    assert _read(swap) == ({"ether7"}, [])


def test_a_vrrp_instance_is_left_out() -> None:
    tree = get_codec("mikrotik_routeros").parse(TEXT + "/interface vrrp\ndisable vr1\n")
    assert not any(i.vrrp_groups for i in tree.interfaces)
    assert any("interface vrrp vr1" in row for row in tree.dropped_tier3_sections)


def test_a_vrrp_instance_that_is_removed_is_not_called_disabled() -> None:
    """The source holds it no more, so no row says that it does."""
    tree = get_codec("mikrotik_routeros").parse(TEXT + "/interface vrrp\nremove vr1\n")
    assert not any(i.vrrp_groups for i in tree.interfaces)
    assert not any("vr1" in row or "holds disabled" in row for row in tree.dropped_tier3_sections)


def test_another_line_of_the_menu_keeps_its_row() -> None:
    assert _read("/interface\ndisable wan\nset wan mtu=1400")[1] == ["/interface"]


@pytest.mark.parametrize(("target", "port"), [
    ("cisco_iosxe_cli", r"(?m)^interface GigabitEthernet0/2\n(?: .*\n)*? +shutdown$"),
    ("arista_eos", r"(?m)^interface Ethernet2\n(?: .*\n)*? +shutdown$"),
    ("juniper_junos", r"(?m)^set interfaces ge-0/0/2 disable$"),
    ("mikrotik_routeros", r"(?m)^set \[ find default-name=ether2 \].* disabled=yes"),
])
def test_the_output_shuts_the_port(target: str, port: str) -> None:
    out = [
        run_plan_with_checked_names(
            get_codec("mikrotik_routeros"), get_codec(target), text, port_rename_map={},
        ).rendered
        for text in (TEXT, TEXT + ETH + "disable ether2\n")
    ]
    assert not re.search(port, out[0]), out[0]
    assert re.search(port, out[1]), out[1]
