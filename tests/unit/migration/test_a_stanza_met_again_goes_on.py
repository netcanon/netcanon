"""A stanza that is met again goes on with the interface it opened.

A device applies the lines of an interface to one interface, in the order
it meets them, whichever stanza they are in.  Five parsers made a record a
stanza (IOS-XE CLI, NX-OS, OS10, AOS-CX, IOS XR), and a renderer that writes
the first record of a name lost what a later one states, or wrote ``mtu
1500`` where the device's last word is 9000.

What is asked here, of each of the five: a config that states two things
of one interface in two stanzas is translated as the one that states them
in one.  What a stanza MEANS is asked of a value typed by hand, below, and
in each codec's own tests: the comparison alone would pass a parser that
reads both the same wrong way.
"""

from __future__ import annotations

import importlib
import itertools
import re
from pathlib import Path

import pytest

from netcanon.migration.canonical.intent import CanonicalInterface
from netcanon.migration.codecs._one_interface import rows_of_headers
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

#: The interface each platform's text is of, and the lines ahead of it.
_PORT = {
    "cisco_iosxe_cli": "GigabitEthernet1/0/1",
    "cisco_nxos": "Ethernet1/1",
    "dell_os10": "ethernet1/1/1",
    "aruba_aoscx": "1/1/1",
    "cisco_iosxr": "GigabitEthernet0/0/0/1",
}
_AHEAD = {
    "cisco_iosxe_cli": "vlan 20\n!\nvlan 30\n!\nvrf definition blue\n!\nvrf definition red\n!\n",
    "cisco_nxos": "vlan 20\nvlan 30\nvrf context blue\nvrf context red\n",
    "dell_os10": "ip vrf blue\n!\nip vrf red\n!\ninterface vlan20\n!\ninterface vlan30\n!\n",
    "aruba_aoscx": "vrf blue\nvrf red\nvlan 20\nvlan 30\n",
    "cisco_iosxr": "vrf blue\n!\nvrf red\n!\n",
}
_VRF = {
    "cisco_iosxe_cli": "vrf forwarding",
    "cisco_nxos": "vrf member",
    "dell_os10": "ip vrf forwarding",
    "aruba_aoscx": "vrf attach",
    "cisco_iosxr": "vrf",
}
_SOURCES = sorted(_PORT)


def _address(source: str, address: str) -> str:
    if source == "cisco_iosxe_cli":
        return f"ip address {address} 255.255.255.0"
    if source == "cisco_iosxr":
        return f"ipv4 address {address} 255.255.255.0"
    return f"ip address {address}/24"


def _config(source: str, *stanzas: tuple[str, list[str]], ahead: bool = True) -> str:
    text = "hostname s1\n!\n" + (_AHEAD[source] if ahead else "")
    for header, lines in stanzas:
        text += f"interface {header}\n" + "".join(f" {line}\n" for line in lines) + "!\n"
    return text


def _statements(source: str) -> list[list[str]]:
    """Each kind of statement twice, with two values, so that a pair
    states one kind once, or one kind with another value."""
    found = [
        ["description one"], ["description two"],
        [_address(source, "192.0.2.1")], [_address(source, "198.51.100.1")],
        ["ipv6 address 2001:db8::1/64"], ["ipv6 address 2001:db8:1::1/64"],
        ["mtu 1700"], ["mtu 9000"],
        [f"{_VRF[source]} blue"], [f"{_VRF[source]} red"],
        ["shutdown"], ["no shutdown"],
    ]
    if source in ("cisco_iosxe_cli", "cisco_nxos", "dell_os10"):
        found += [
            ["no switchport"],
            ["switchport mode trunk", "switchport trunk allowed vlan 20"],
            ["switchport trunk allowed vlan add 30"],
            ["channel-group 5 mode active"],
        ]
    if source == "cisco_iosxe_cli":
        found += [
            [_address(source, "203.0.113.1") + " secondary"], ["no ip address"],
            ["vrrp 7 ip 192.0.2.9"], ["vrrp 7 priority 120"],
        ]
    if source == "cisco_nxos":
        found += [["hsrp 3", " ip 192.0.2.9"], ["hsrp 3", " priority 120"]]
    if source == "dell_os10":
        found += [["vrrp-group 3", " virtual-address 192.0.2.9"], ["vrrp-group 3", " priority 120"]]
    if source == "aruba_aoscx":
        found += [["vlan trunk native 20", "vlan trunk allowed 20"], ["vlan access 30"], ["lag 5"]]
    if source == "cisco_iosxr":
        found += [["bundle id 5 mode active"], ["ipv4 mtu 1400"]]
    return found


def _job(source: str, target: str, text: str):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


def _said(job) -> tuple:
    return (
        job.status.value, job.rendered,
        sorted(job.warnings), sorted(job.dropped_tier3_sections),
    )


@pytest.mark.parametrize("source", _SOURCES)
def test_two_stanzas_are_translated_as_one(source: str) -> None:
    """Every pair of statements, in both orders.  Each pair onto one
    target, the targets in turn: the parser is what is asked, and every
    target is asked with many pairs."""
    port, targets = _PORT[source], itertools.cycle(sorted(list_public_codecs()))
    base = ["no switchport"] if "switchport" in str(_statements(source)) else []
    asked: dict[str, int] = {}
    for first, second in itertools.permutations(_statements(source), 2):
        target = next(targets)
        together = _job(source, target, _config(source, (port, [*base, *first, *second])))
        apart = _job(source, target, _config(source, (port, [*base, *first]), (port, second)))
        assert _said(apart) == _said(together), (target, first, second)
        asked[target] = asked.get(target, 0) + 1
    assert set(asked) == set(list_public_codecs())
    assert min(asked.values()) >= 10


@pytest.mark.parametrize("source", _SOURCES)
def test_the_last_word_is_the_interfaces(source: str) -> None:
    """Typed by hand: one record, in the place of the first stanza, with
    what either stanza states and the later of two values."""
    port, other = _PORT[source], _PORT[source][:-1] + "2"
    text = _config(
        source,
        (port, ["description one", _address(source, "192.0.2.1"), "mtu 1700"]),
        (other, ["description between"]),
        (port, ["description two", "ipv6 address 2001:db8::1/64"]),
    )
    tree = get_codec(source).parse(text)
    ports = [i for i in tree.interfaces if not i.name.lower().startswith("vlan")]
    assert [i.name for i in ports] == [port, other]
    first = ports[0]
    assert first.description == "two"
    assert [a.ip for a in first.ipv4_addresses] == ["192.0.2.1"]
    assert [a.ip for a in first.ipv6_addresses] == ["2001:db8::1"]
    alone = get_codec(source).parse(_config(source, (port, ["mtu 1700"])))
    assert first.mtu == next(i.mtu for i in alone.interfaces if i.name == port) is not None


@pytest.mark.parametrize("target", sorted(list_public_codecs()))
@pytest.mark.parametrize("source", _SOURCES)
def test_what_a_later_stanza_states_is_in_the_output(source: str, target: str) -> None:
    """Read in the text of the output, for no reader's sake."""
    port = _PORT[source]
    base = ["no switchport"] if source in ("cisco_iosxe_cli", "cisco_nxos", "dell_os10") else []
    job = _job(source, target, _config(
        source, (port, [*base, "description zzfirst"]),
        (port, ["description zzlast", _address(source, "192.0.2.1")]), ahead=False,
    ))
    if port not in str(job.port_drops):
        assert "192.0.2.1" in job.rendered
    if target != "opnsense" and port not in str(job.port_drops):
        assert "zzlast" in job.rendered
    assert "zzfirst" not in job.rendered


#: By platform, a first stanza that ends inside a block: the block's
#: lines, as they stand below the interface.
_ENDS_IN_A_BLOCK = {
    "cisco_iosxe_cli": [["vrrp 7 address-family ipv4", " address 192.0.2.9 primary"]],
    "cisco_nxos": [
        ["hsrp 3", " ip 192.0.2.9"],
        ["vrrp 3", " address 192.0.2.9"],
        ["vrrpv3 3 address-family ipv6", " address fe80::9 primary"],
    ],
    "dell_os10": [
        ["vrrp-group 3", " virtual-address 192.0.2.9"],
        ["vrrp-ipv6-group 3", " virtual-address fe80::9"],
    ],
    "aruba_aoscx": [
        ["vrrp 3 address-family ipv4", " address 192.0.2.9 primary", " no shutdown"],
        ["vrrp 4", " priority 3"],
    ],
    "cisco_iosxr": [["ptp", " profile a"]],
}


@pytest.mark.parametrize(("source", "block"), [
    (source, block) for source, blocks in _ENDS_IN_A_BLOCK.items() for block in blocks
])
@pytest.mark.parametrize("depth", [1, 3, 6])
def test_a_block_ends_with_its_stanza(source: str, block: list[str], depth: int) -> None:
    """A line of the later stanza is the interface's, however deep it is
    indented: the block the first one ended in is not open any more."""
    port = "vlan 20" if source == "aruba_aoscx" else _PORT[source]
    text = "hostname s1\n!\n" + ("vlan 20\nrouter vrrp enable\n" if port == "vlan 20" else "")
    text += f"interface {port}\n {_address(source, '192.0.2.1')}\n"
    text += "".join(f" {line}\n" for line in block)
    later = " " * depth
    text += f"!\ninterface {port}\n{later}description last\n{later}shutdown\n"
    found = [
        i for i in get_codec(source).parse(text).interfaces
        if i.name.replace(" ", "").lower() == port.replace(" ", "").lower()
    ]
    assert [(i.description, i.enabled) for i in found] == [("last", False)]


@pytest.mark.parametrize(("source", "first", "again"), [
    ("cisco_iosxe_cli", "GigabitEthernet1/0/1", "gigabitethernet 1/0/1"),
    ("cisco_iosxe_cli", "Serial0/0/0.5", "Serial0/0/0.5 point-to-point"),
    ("cisco_iosxe_cli", "Vlan10", "vlan 10"),
    ("cisco_nxos", "Ethernet1/1", "ethernet 1/1"),
    ("cisco_nxos", "port-channel5", "port-channel 5"),
    ("dell_os10", "ethernet1/1/1", "Ethernet 1/1/1"),
    ("dell_os10", "vlan10", "Vlan 10"),
    ("aruba_aoscx", "vlan 10", "vlan10"),
    ("aruba_aoscx", "lag 5 multi-chassis", "lag 5"),
    ("cisco_iosxr", "GigabitEthernet0/0/0/1", "gigabitethernet 0/0/0/1"),
    ("cisco_iosxr", "GigabitEthernet0/0/0/1", "GigabitEthernet0/0/0/1 l2transport"),
])
def test_two_ways_to_write_one_header(source: str, first: str, again: str) -> None:
    for one, two in ((first, again), (again, first)):
        tree = get_codec(source).parse(_config(
            source, (one, ["description first"]), (two, ["description last"]), ahead=False,
        ))
        assert [i.description for i in tree.interfaces] == ["last"], (one, two)


@pytest.mark.parametrize(("source", "again", "line", "lag"), [
    ("cisco_iosxe_cli", "port-channel 5", "channel-group 5 mode active", "Port-channel5"),
    ("cisco_nxos", "Port-Channel 5", "channel-group 5 mode active", "port-channel5"),
    ("dell_os10", "Port-Channel 5", "channel-group 5 mode active", "port-channel5"),
    ("cisco_iosxr", "bundle-ether 5", "bundle id 5 mode active", "Bundle-Ether5"),
    ("aruba_aoscx", "LAG 5", "lag 5", "lag 5"),
])
def test_a_lag_in_another_letter_case_is_one_lag(source: str, again: str, line: str, lag: str) -> None:
    port, mode = _PORT[source], ["lacp mode active"] if source == "aruba_aoscx" else []
    for heads in ((again,), (lag, again), (again, lag)):
        tree = get_codec(source).parse(_config(
            source, *((head, ["description one", *mode]) for head in heads), (port, [line]), ahead=False,
        ))
        assert [(x.name, x.members, x.mode) for x in tree.lags] == [(lag, [port], "active")]


def test_the_hash_of_a_bundle_is_said_by_the_name_of_its_lag() -> None:
    line = "bundle load-balancing hash dst-ip"
    text = "".join(
        f"interface {head}\n {line}\n!\n" for head in ("Bundle-Ether5", "bundle-ether 5", _PORT["cisco_iosxr"])
    )
    [row] = get_codec("cisco_iosxr").parse(text).dropped_tier3_sections
    assert row.count("Bundle-Ether5") == 1
    assert "bundle-ether" not in row
    assert _PORT["cisco_iosxr"] not in row


@pytest.mark.parametrize("both", [True, False])
@pytest.mark.parametrize(("source", "again", "line", "lag"), [
    ("cisco_iosxe_cli", "gigabitethernet 1/0/1", "channel-group 5 mode active", "Port-channel5"),
    ("cisco_nxos", "ethernet 1/1", "channel-group 5 mode active", "port-channel5"),
    ("dell_os10", "Ethernet 1/1/1", "channel-group 5 mode active", "port-channel5"),
    ("cisco_iosxr", "gigabitethernet 0/0/0/1", "bundle id 5 mode active", "Bundle-Ether5"),
])
def test_a_lag_has_the_port_once_by_the_name_of_its_record(
    source: str, again: str, line: str, lag: str, both: bool,
) -> None:
    port = _PORT[source]
    for one, two in ((port, again), (again, port)):
        tree = get_codec(source).parse(_config(
            source, (one, [line] if both else ["description one"]), (two, [line]), ahead=False,
        ))
        [name] = [i.name for i in tree.interfaces if i.lag_member_of]
        assert [(x.name, x.members) for x in tree.lags] == [(lag, [name])]
        assert tree.dropped_tier3_sections == []


@pytest.mark.parametrize(("source", "first", "again"), [
    ("cisco_iosxe_cli", "Port-channel 1", "Port-channel 2"),
    ("cisco_nxos", "port-channel 1", "port-channel 2"),
    ("dell_os10", "port-channel 1", "port-channel 2"),
    ("aruba_aoscx", "lag 1", "lag 2"),
    ("aruba_aoscx", "1/1/1", "1/1/1.10"),
    ("cisco_iosxr", "Bundle-Ether 1", "Bundle-Ether 2"),
])
def test_two_interfaces_stay_two(source: str, first: str, again: str) -> None:
    tree = get_codec(source).parse(_config(
        source, (first, ["description first"]), (again, ["description last"]), ahead=False,
    ))
    assert [i.description for i in tree.interfaces] == ["first", "last"]


def _taken_back(source: str, line: str, *, again: bool = True) -> str:
    port = _PORT[source]
    text = _config(source, (port, ["description one"]), ahead=False) + line + "\n!\n"
    return text + (f"interface {port}\n description two\n" if again else "")


def _rows(job) -> list[str]:
    return [row for row in job.dropped_tier3_sections if "taken back" in row]


@pytest.mark.parametrize("again", [True, False])
@pytest.mark.parametrize("words", ["no interface", "default interface", "NO  interface"])
@pytest.mark.parametrize("source", _SOURCES)
def test_an_interface_that_is_taken_back_is_said(source: str, words: str, again: bool) -> None:
    text = _taken_back(source, f"{words} {_PORT[source]}", again=again)
    job = _job(source, "arista_eos", text)
    assert [row.split(":")[0] for row in _rows(job)] == [f"interface {_PORT[source]}"]
    assert job.status.value == "partial"
    without = _job(source, "arista_eos", text.replace(f"{words} {_PORT[source]}\n", ""))
    assert without.status.value == "completed"
    assert _rows(without) == []


@pytest.mark.parametrize("line", [
    "default interface GigabitEthernet1/0/7", "no interface Vlan10", "no ip http server",
])
def test_a_line_that_takes_nothing_back_says_nothing(line: str) -> None:
    job = _job("cisco_iosxe_cli", "arista_eos", _taken_back("cisco_iosxe_cli", line))
    assert _rows(job) == []
    # Ahead of the stanza it takes back nothing the config states.
    text = "default interface GigabitEthernet1/0/1\n!\n" + _config(
        "cisco_iosxe_cli", ("GigabitEthernet1/0/1", ["description one"]), ahead=False,
    )
    assert _rows(_job("cisco_iosxe_cli", "arista_eos", text)) == []


@pytest.mark.parametrize(("source", "line"), [
    ("cisco_iosxe_cli", "default interface range GigabitEthernet1/0/1 - 4"),
    ("cisco_nxos", "default interface Ethernet1/1-4"),
    ("cisco_nxos", "default interface Ethernet1/1,Ethernet1/3"),
])
def test_a_line_that_takes_back_a_range_names_each_ahead_of_it(source: str, line: str) -> None:
    assert len(_rows(_job(source, "arista_eos", _taken_back(source, line)))) == 1


def test_the_rows_are_bounded() -> None:
    text = "hostname s1\n!\n" + "".join(
        f"interface Loopback{n}\n description n\n!\nno interface Loopback{n}\n!\n"
        for n in range(1, 251)
    )
    rows = [
        row for row in get_codec("cisco_iosxe_cli").parse(text).dropped_tier3_sections
        if "taken back" in row
    ]
    assert len(rows) == 201
    assert rows[-1].startswith("interface: more of them")


def test_a_line_for_another_lag_takes_nothing_back() -> None:
    """The hyphen of ``Port-channel7`` is no range."""
    text = _taken_back("cisco_iosxe_cli", "no interface Port-channel7")
    assert _rows(_job("cisco_iosxe_cli", "arista_eos", text)) == []


@pytest.mark.parametrize(("source", "short"), [
    ("cisco_iosxe_cli", "Gi1/0/1"), ("cisco_iosxe_cli", "gi 1/0/1"),
    ("cisco_nxos", "Eth1/1"), ("dell_os10", "eth1/1/1"), ("cisco_iosxr", "Gi0/0/0/1"),
])
def test_a_short_form_of_a_name_is_said(source: str, short: str) -> None:
    """Onto its own platform as well, where the output keeps both names
    and nothing else holds the job."""
    port = _PORT[source]
    for one, two in ((port, short), (short, port)):
        job = _job(source, source, _config(
            source, (one, ["description one"]), (two, ["mtu 1700"]), ahead=False,
        ))
        rows = [row for row in job.dropped_tier3_sections if "a short form of" in row]
        assert [row.split(":")[0] for row in rows] == [f"interface {short.replace(' ', '')}"]
        assert f"a short form of {port}," in rows[0]
        assert job.status.value == "partial"


def test_names_that_only_look_alike_are_not_said() -> None:
    names = [
        "GigabitEthernet1/0/1", "GigabitEthernet1/0/11", "Gi1/0/2", "TenGigabitEthernet1/0/1",
        "TwentyFiveGigE1/0/1", "Vlan10", "Loopback10", "Port-channel10", "Tunnel10",
    ]
    text = _config("cisco_iosxe_cli", *((name, ["description n"]) for name in names), ahead=False)
    rows = get_codec("cisco_iosxe_cli").parse(text).dropped_tier3_sections
    assert not [row for row in rows if "a short form of" in row]


@pytest.mark.parametrize("apart", [True, False])
@pytest.mark.parametrize("source", _SOURCES)
def test_two_vrfs_hold_the_job(source: str, apart: bool) -> None:
    """The last is the interface's; whether the address ahead of it still
    is, differs by platform."""
    port, vrf = _PORT[source], _VRF[source]
    base = ["no switchport"] if source in ("cisco_iosxe_cli", "cisco_nxos", "dell_os10") else []
    first = [*base, f"{vrf} blue", _address(source, "192.0.2.1")]

    def job_of(last: str):
        stanzas = [(port, first), (port, [f"{vrf} {last}"])] if apart else [(port, [*first, f"{vrf} {last}"])]
        return _job(source, "arista_eos", _config(source, *stanzas))

    def rows_of(job) -> list[str]:
        return [row for row in job.dropped_tier3_sections if "more than one VRF" in row]

    job = job_of("red")
    assert job.status.value == "partial"
    assert [row.split(":")[:2] for row in rows_of(job)] == [
        [f"interface {port}", " states more than one VRF (blue, red)"],
    ]
    assert "vrf red" in job.rendered and "vrf blue\n   ip" not in job.rendered
    same = job_of("blue")
    assert same.status.value == "completed" and not rows_of(same)


def _eos(*stanzas: list[str]) -> str:
    """An EOS config with one routed port, its lines in these stanzas."""
    text = "hostname s1\n!\nvrf instance blue\n!\nvrf instance red\n!\n"
    for lines in stanzas:
        text += "interface Ethernet1\n" + "".join(f"   {line}\n" for line in lines) + "!\n"
    return text


@pytest.mark.parametrize("apart", [True, False])
@pytest.mark.parametrize(("first", "last", "both"), [
    ("vrf blue", "vrf red", "blue, red"),
    ("vrf red", "vrf blue", "red, blue"),
    ("vrf blue", "vrf forwarding red", "blue, red"),
    ("vrf forwarding blue", "vrf red", "blue, red"),
    ("vrf forwarding blue", "vrf forwarding red", "blue, red"),
    ("vrf blue", "vrf blue", ""),
    ("vrf blue", "vrf forwarding blue", ""),
    ("vrf forwarding blue", "vrf blue", ""),
])
def test_two_vrfs_of_an_eos_port_hold_the_job(
    first: str, last: str, both: str, apart: bool,
) -> None:
    """EOS had one record an interface before the five above did, and is
    asked here.  It has two forms of the line, and they are one
    statement.  The row names both VRFs in the order of the text and does
    not say which of them is meant."""
    lines = ["no switchport", first, "ip address 192.0.2.1/24"]
    stanzas = [lines, [last]] if apart else [[*lines, last]]
    job = _job("arista_eos", "arista_eos", _eos(*stanzas))
    assert job.dropped_tier3_sections == ([
        f"interface Ethernet1: states more than one VRF ({both}): the output has the last, "
        "with the addresses that are stated ahead of it; the job is partial for this",
    ] if both else [])
    assert job.status.value == ("partial" if both else "completed")
    # The port is in the last one, and has one VRF line.
    port = job.rendered.split("interface Ethernet1\n")[1].split("!")[0]
    assert re.findall(r"^ +vrf (.+)$", port, re.M) == [last.split()[-1]]
    assert "192.0.2.1/24" in port


@pytest.mark.parametrize(("line", "vrf"), [
    ("vrf forwarding", "forwarding"),
    ("vrf red trailing", "red"),
    ("vrf forwarding red trailing", "red"),
    ("vrf instance red", ""),
    ("vrf definition red", ""),
])
def test_the_name_an_eos_vrf_line_gives(line: str, vrf: str) -> None:
    """A VRF can be called ``forwarding``; ``vrf instance`` and ``vrf
    definition`` declare one, and put no port in it."""
    (port,) = get_codec("arista_eos").parse(_eos(["no switchport", line])).interfaces
    assert port.vrf == vrf


def test_the_rows_of_two_vrfs_are_bounded() -> None:
    text = "hostname s1\n!\n" + "".join(
        f"interface Loopback{n}\n vrf forwarding blue\n vrf forwarding red\n!\n"
        for n in range(1, 251)
    )
    rows = [
        row for row in get_codec("cisco_iosxe_cli").parse(text).dropped_tier3_sections
        if "more than one VRF" in row or "more of them state" in row
    ]
    assert len(rows) == 201
    assert rows[-1].startswith("interface: more of them state more than one VRF")


@pytest.mark.parametrize("depth", [1, 2, 4])
def test_a_later_stanza_has_an_indent_of_its_own(depth: int) -> None:
    """IOS-XE's own lines of an interface are at the indent of the first
    line of their stanza, a submode's deeper."""
    text = (
        "hostname r1\n!\ninterface GigabitEthernet0/0/1.10\n  ip address 192.0.2.1 255.255.255.0\n"
        f"!\ninterface GigabitEthernet0/0/1.10\n{' ' * depth}encapsulation dot1Q 10\n!\n"
    )
    found = get_codec("cisco_iosxe_cli").parse(text).interfaces
    assert [i.dot1q_vlan for i in found] == [10]


@pytest.mark.parametrize(("source", "one", "two"), [
    ("cisco_iosxr", "tunnel-ip1", "tunnel-ipsec1"), ("cisco_iosxr", "tunnel-te1", "tunnel1"),
    ("cisco_nxos", "vfc1", "vfc-port-channel1"),
    ("cisco_iosxe_cli", "Ethernet1/1", "Ethernet-Internal1/1"),
])
def test_a_kind_of_interface_is_no_short_form_of_another(source: str, one: str, two: str) -> None:
    records = [CanonicalInterface(name=name) for name in (one, two)]
    assert rows_of_headers("", lambda line: None, str, records) == []
    text = _config(source, (one, ["description one"]), (two, ["description two"]), ahead=False)
    assert not [row for row in get_codec(source).parse(text).dropped_tier3_sections if "short form" in row]


def test_a_name_with_no_type_is_no_short_form() -> None:
    """AOS-CX names a port by its number alone, which every other name
    of that number would begin with; a name with no number has nothing
    to be compared by."""
    names = ["1/1/1", "vlan1/1/1", "mgmt", "mgmtother"]
    records = [CanonicalInterface(name=name) for name in names]
    assert rows_of_headers("", lambda line: None, str, records) == []


# ---------------------------------------------------------------------------
# A VTEP has a reader of its own
# ---------------------------------------------------------------------------

_VNI_10 = ("vni 10010", "    vlan 10")
_VNI_20 = ("vni 10020", "    vlan 20")


def _vxlan(*stanzas: tuple[int, tuple[str, ...]]) -> str:
    """The stanzas of ``interface vxlan 1``: each its indent and lines."""
    return "hostname s1\n!\nvlan 10\nvlan 20\n" + "".join(
        "interface vxlan 1\n" + "".join(" " * depth + line + "\n" for line in lines)
        for depth, lines in stanzas
    )


@pytest.mark.parametrize("depth", [1, 2, 4, 8])
@pytest.mark.parametrize("second", [
    _VNI_20, ("no shutdown", *_VNI_20), ("source ip 192.0.2.1", *_VNI_20), (*_VNI_20, "no shutdown"),
])
def test_the_stanzas_of_an_aoscx_vtep_are_one(second: tuple[str, ...], depth: int) -> None:
    """What the second states is the VTEP's, whichever of the two brings
    it up or states its source, and at whatever indent."""
    first = [line for line in ("source ip 192.0.2.1", "no shutdown") if line not in second]
    text = _vxlan((4, (*first, *_VNI_10)), (depth, second))
    tree = get_codec("aruba_aoscx").parse(text)
    assert [(v.vni, v.vlan_id, v.source_address) for v in tree.vxlan_vnis] == [
        (10010, 10, "192.0.2.1"), (10020, 20, "192.0.2.1"),
    ]
    assert tree.dropped_tier3_sections == []


@pytest.mark.parametrize("depth", [2, 4, 8])
def test_an_open_vni_ends_with_its_stanza(depth: int) -> None:
    """``vlan 20`` of the second stanza is not of the VNI the first ended
    in, however deep it is indented."""
    text = _vxlan((4, ("source ip 192.0.2.1", "no shutdown", *_VNI_10)), (depth, ("vlan 20", *_VNI_20)))
    tree = get_codec("aruba_aoscx").parse(text)
    assert [(v.vni, v.vlan_id) for v in tree.vxlan_vnis] == [(10010, 10), (10020, 20)]
    assert len(tree.dropped_tier3_sections) == 1 and "1 other line(s)" in tree.dropped_tier3_sections[0]


@pytest.mark.parametrize(("first", "last", "up"), [
    ("no shutdown", "shutdown", False), ("shutdown", "no shutdown", True),
])
def test_a_vtep_is_up_or_shut_by_its_last_word(first: str, last: str, up: bool) -> None:
    text = _vxlan((4, ("source ip 192.0.2.1", first, *_VNI_10)), (4, (last,)))
    tree = get_codec("aruba_aoscx").parse(text)
    assert [v.vni for v in tree.vxlan_vnis] == ([10010] if up else [])
    assert bool([row for row in tree.dropped_tier3_sections if row.startswith("shutdown: ")]) is not up


def test_two_vteps_stay_two() -> None:
    text = _vxlan((4, ("source ip 192.0.2.1", "no shutdown", *_VNI_10))) + (
        "interface vxlan 2\n    vni 10020\n        vlan 20\n"
    )
    tree = get_codec("aruba_aoscx").parse(text)
    assert [v.vni for v in tree.vxlan_vnis] == [10010]
    assert [row.partition(" (")[0] for row in tree.dropped_tier3_sections] == ["shutdown: interface vxlan 2"]


def test_a_vtep_that_is_taken_back_is_said() -> None:
    text = _vxlan((4, ("source ip 192.0.2.1", "no shutdown", *_VNI_10))) + "no interface vxlan 1\n"
    rows = _rows(get_codec("aruba_aoscx").parse(text))
    assert [row.partition(":")[0] for row in rows] == ["interface vxlan 1"]


# ---------------------------------------------------------------------------
# The committed inputs, every stanza cut in two
# ---------------------------------------------------------------------------

_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
_DIRS = {
    "cisco_iosxe_cli": ("real/cisco_iosxe", "synthetic/cisco_iosxe_cli", "iosxe"),
    "cisco_nxos": ("real/cisco_nxos", "synthetic/cisco_nxos"),
    "dell_os10": ("real/dell_os10", "synthetic/dell_os10"),
    "aruba_aoscx": ("real/aruba_aoscx", "synthetic/aruba_aoscx"),
    "cisco_iosxr": ("real/cisco_iosxr", "synthetic/cisco_iosxr"),
}


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _cut(source: str, text: str, *, apart: bool, lower: bool) -> tuple[str, int]:
    """*text* with each interface stanza cut ahead of one of its own lines
    (not of a block's in it), and how many were.  The second part stands
    directly behind the first, or, *apart*, at the end of the config; its
    header is the first one's, or that in *lower* case."""
    header = importlib.import_module(f"netcanon.migration.codecs.{source}.parse")._IFACE_RE
    lines = text.splitlines()
    out: list[str] = []
    later: list[str] = []
    number = cut = 0
    while number < len(lines):
        head = lines[number]
        out.append(head)
        number += 1
        if not header.match(head):
            continue
        body = []
        while number < len(lines) and lines[number][:1].isspace():
            body.append(lines[number])
            number += 1
        own = [
            place for place, line in enumerate(body)
            if place and line.strip(" !") and _indent(line) == _indent(body[0])
        ]
        if not own:
            out += body
            continue
        at = own[len(own) // 2]
        cut += 1
        out += body[:at]
        again = head.lower() if lower else head
        if apart:
            later += [again, *body[at:], "!"]
        else:
            out += ["!", again, *body[at:]]
    end = next((place for place in reversed(range(len(out))) if out[place].strip() == "end"), len(out))
    out[end:end] = ["!", *later]
    return "\n".join(out) + "\n", cut


def _meaning(tree) -> dict:
    """The tree, without what the place of a line in the text decides: the
    line numbers in a row, and the order of a LAG's members.  A row can
    also show the header its line stands under, as it is written."""
    found = tree.model_dump()
    found["dropped_tier3_sections"] = sorted(
        re.sub(r"\d+", "#", row.lower()) for row in tree.dropped_tier3_sections
    )
    for lag in found["lags"]:
        lag["members"] = sorted(lag["members"])
    return found


@pytest.mark.parametrize("source", _SOURCES)
def test_the_committed_inputs_with_every_stanza_cut_in_two(source: str) -> None:
    """Whatever reads an interface's lines, and wherever: what a config
    says is the same with each stanza of it in two parts."""
    parse, cut = get_codec(source).parse, 0
    for path in sorted(p for name in _DIRS[source] for p in (_FIXTURES / name).iterdir()):
        if not path.is_file() or path.suffix.lower() in {".md", ".xml", ".json", ".yaml", ".yml"}:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        whole = parse(text)
        for apart, lower in itertools.product((False, True), repeat=2):
            in_two, stanzas = _cut(source, text, apart=apart, lower=lower)
            tree, how = parse(in_two), (path.name, apart, lower)
            assert _meaning(tree) == _meaning(whole), how
            # The notes of the parser as well, which no dump of a tree shows.
            assert tree.interfaces == whole.interfaces, how
            assert tree.vlans == whole.vlans, how
            cut += stanzas
    # Each way: a cut that finds no stanza would pass whatever is read.
    assert cut >= 4 * 50
