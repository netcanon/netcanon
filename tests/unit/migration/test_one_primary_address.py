"""An interface has one primary IPv4 address, and it is the source's.

Six platforms mark every address of an interface that is not the
primary one (``secondary``), and a line without the word takes the
place of the one before it.  Junos, RouterOS, VyOS and AOS-S state
several addresses as equals, so their parsers marked none, and a port
of two addresses was written on EOS, NX-OS, AOS-CX, OS10 and IOS XR
as two lines with no ``secondary``: the switch kept the last alone,
in a job that said ``completed``.  And a config that states its
secondary address first came out of the targets that write by
position (IOS-XE, FortiOS, OPNsense) with the two the wrong way
round.

What hid it: the target's own parser reads two lines with no
``secondary`` as two addresses with no mark, which is what the
source's tree held.  So each output is read here as TEXT, by a reader
for each target's grammar, and what each source states is written
beside it by hand.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration._primary_address import (
    LOWEST_IS_PRIMARY,
    SAYS_SECONDARY,
    primary_address_first,
)
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalVlan,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

from .test_vlan_members_reach_the_output import CAPTURES

LOW, HIGH = "192.0.2.1", "198.51.100.1"
MASK = "255.255.255.0"

#: Sources, each with one interface of two addresses, and the primary
#: one as the platform has it.  Where the grammar has a word for the
#: other address, that line comes FIRST and the primary is the higher
#: of the two, so that neither the order nor the numbers give it away.
SOURCES: dict[str, tuple[str, str, str]] = {
    "ios-xe": ("cisco_iosxe_cli", HIGH, (
        "version 17.9\nhostname r1\n!\ninterface GigabitEthernet1/0/1\n no switchport\n"
        f" ip address {LOW} {MASK} secondary\n ip address {HIGH} {MASK}\n!\nend\n"
    )),
    "ios-xr": ("cisco_iosxr", HIGH, (
        "!! IOS XR Configuration 7.3.1\nhostname r1\ninterface GigabitEthernet0/0/0/1\n"
        f" ipv4 address {LOW} {MASK} secondary\n ipv4 address {HIGH} {MASK}\n!\nend\n"
    )),
    "nx-os": ("cisco_nxos", HIGH, (
        "!Command: show running-config\nversion 9.3(9) Bios:version 05.45\nhostname r1\n"
        "interface Ethernet1/1\n  no switchport\n"
        f"  ip address {LOW}/24 secondary\n  ip address {HIGH}/24\n"
    )),
    "eos": ("arista_eos", HIGH, (
        "! device: r1 (DCS-7050SX3-48YC8, EOS-4.27.3F)\n!\nhostname r1\n!\n"
        "interface Ethernet1\n   no switchport\n"
        f"   ip address {LOW}/24 secondary\n   ip address {HIGH}/24\n!\nend\n"
    )),
    "aos-cx": ("aruba_aoscx", HIGH, (
        "!\n!Version ArubaOS-CX GL.10.10.1000\nhostname r1\ninterface 1/1/1\n"
        "    no shutdown\n    routing\n"
        f"    ip address {LOW}/24 secondary\n    ip address {HIGH}/24\n"
    )),
    "os10": ("dell_os10", HIGH, (
        "! Version 10.5.4.0\n!\nhostname r1\n!\ninterface ethernet1/1/1\n no shutdown\n"
        f" no switchport\n ip address {LOW}/24 secondary\n ip address {HIGH}/24\n!\n"
    )),
    "fortios": ("fortigate_cli", HIGH, (
        "#config-version=FGT60F-7.2.5-FW-build1517-230606:opmode=0:vdom=0:user=admin\n"
        "config system interface\n    edit \"port1\"\n"
        "        set secondary-IP enable\n        config secondaryip\n            edit 1\n"
        f"                set ip {LOW} {MASK}\n            next\n        end\n"
        f"        set ip {HIGH} {MASK}\n    next\nend\n"
    )),
    # Equals, in the order the config states them.
    "routeros": ("mikrotik_routeros", HIGH, (
        "# 2024-01-01 00:00:00 by RouterOS 7.14.3\n/interface ethernet\n"
        "set [ find default-name=ether1 ] name=ether1\n/ip address\n"
        f"add address={HIGH}/24 interface=ether1\nadd address={LOW}/24 interface=ether1\n"
    )),
    "vyos": ("vyos", HIGH, (
        "interfaces {\n    ethernet eth1 {\n"
        f"        address {HIGH}/24\n        address {LOW}/24\n    }}\n}}\n"
    )),
    "aos-s, a VLAN": ("aruba_aoss", HIGH, (
        "; J9729A Configuration Editor; Created on release #WB.16.10.0001\n"
        "hostname \"r1\"\nvlan 10\n   name \"V10\"\n   untagged 1-4\n"
        f"   ip address {HIGH} {MASK}\n   ip address {LOW} {MASK}\n   exit\n"
    )),
    # Equals too, and the lowest is the primary, wherever it stands...
    "junos": ("juniper_junos", LOW, (
        "set system host-name r1\n"
        f"set interfaces ge-0/0/1 unit 0 family inet address {HIGH}/24\n"
        f"set interfaces ge-0/0/1 unit 0 family inet address {LOW}/24\n"
    )),
    "junos, a VLAN": ("juniper_junos", LOW, (
        "set system host-name r1\nset vlans V10 vlan-id 10\nset vlans V10 l3-interface irb.10\n"
        f"set interfaces irb unit 10 family inet address {HIGH}/24\n"
        f"set interfaces irb unit 10 family inet address {LOW}/24\n"
    )),
    # ... unless one is stated to be.
    "junos, stated": ("juniper_junos", HIGH, (
        "set system host-name r1\n"
        f"set interfaces ge-0/0/1 unit 0 family inet address {LOW}/24 preferred\n"
        f"set interfaces ge-0/0/1 unit 0 family inet address {HIGH}/24 primary\n"
    )),
    "junos, a VLAN, stated": ("juniper_junos", HIGH, (
        "set system host-name r1\nset vlans V10 vlan-id 10\nset vlans V10 l3-interface irb.10\n"
        f"set interfaces irb unit 10 family inet address {LOW}/24\n"
        f"set interfaces irb unit 10 family inet address {HIGH}/24 primary\n"
    )),
}

_ADDRESS = re.compile(rf"({re.escape(LOW)}|{re.escape(HIGH)})(?=[/ \"<]|$)")


def _by_the_word(text: str) -> tuple[list[str], list[str]]:
    """The addresses on lines without and with ``secondary``."""
    lines = [
        line for line in text.splitlines()
        if re.match(r"\s+(?:ip|ipv4) address ", line) and _ADDRESS.search(line)
    ]
    return (
        [_ADDRESS.search(x)[1] for x in lines if not x.endswith(" secondary")],
        [_ADDRESS.search(x)[1] for x in lines if x.endswith(" secondary")],
    )


def _in_order(line: str):
    """A reader of the addresses in the order of the lines *line* matches."""
    def read(text: str) -> tuple[list[str], list[str]]:
        found = [
            _ADDRESS.search(x)[1] for x in text.splitlines()
            if re.match(line, x) and _ADDRESS.search(x)
        ]
        found = list(dict.fromkeys(found))
        return found[:1], found[1:]
    return read


def _fortios(text: str) -> tuple[list[str], list[str]]:
    """``set ip`` of the interface's edit, and those of ``config secondaryip``."""
    primary, rest, inner = [], [], False
    for line in text.splitlines():
        inner = (inner or line.strip() == "config secondaryip") and line.strip() != "end"
        if line.strip().startswith("set ip ") and _ADDRESS.search(line):
            (rest if inner else primary).append(_ADDRESS.search(line)[1])
    return primary, rest


def _junos(text: str) -> tuple[list[str], list[str]]:
    """The address stated ``primary``, else the lowest; and the others."""
    held, stated = [], []
    for line in text.splitlines():
        m = re.match(r"set interfaces \S+ unit \d+ family inet address (\S+)/24( primary)?$", line)
        if m:
            held.append(m[1])
            if m[2]:
                stated.append(m[1])
    held = list(dict.fromkeys(held))
    primary = stated or [a for a in (LOW, HIGH) if a in held][:1]
    return primary, [a for a in held if a not in primary]


#: How each target's OUTPUT says which address is the primary one.
READERS = {
    "arista_eos": _by_the_word,
    "aruba_aoscx": _by_the_word,
    "cisco_iosxe_cli": _by_the_word,
    "cisco_iosxr": _by_the_word,
    "cisco_nxos": _by_the_word,
    "dell_os10": _by_the_word,
    "aruba_aoss": _in_order(r"\s+ip address "),
    "cisco_iosxe": _in_order(r".*<(?:\w+:|\w+-\w+:)?ip>"),
    "fortigate_cli": _fortios,
    "juniper_junos": _junos,
    "mikrotik_routeros": _in_order(r"add address="),
    "opnsense": _in_order(r"\s*<ipaddr>"),
    "vyos": _in_order(r"\s+address "),
}

#: The targets with one address an interface: the primary one is
#: written, and the other is a declared loss of the job.
ONE_ADDRESS = {"opnsense"}

#: The cells whose output has NEITHER address, which is not this
#: module's matter: AOS-S has no routed port and no name for these
#: three; and an address that is on a VLAN's record alone is written by
#: the targets that make an interface of it, and declared a loss by the
#: others.  Compared for equality, so that a cell mended leaves the set.
IN_NO_LINE = {
    ("nx-os", "aruba_aoss"), ("aos-cx", "aruba_aoss"), ("os10", "aruba_aoss"),
    ("aos-s, a VLAN", "cisco_iosxr"), ("aos-s, a VLAN", "vyos"),
    *(
        (source, target)
        for source in ("junos, a VLAN", "junos, a VLAN, stated")
        for target in ("cisco_iosxe", "cisco_iosxr", "mikrotik_routeros", "opnsense", "vyos")
    ),
}


def test_every_public_codec_has_a_reader() -> None:
    assert set(READERS) == set(list_public_codecs())


@pytest.mark.parametrize("target", sorted(READERS))
@pytest.mark.parametrize("source", sorted(SOURCES))
def test_the_primary_address_is_the_sources(source: str, target: str) -> None:
    codec, primary, text = SOURCES[source]
    job = run_plan_with_checked_names(
        get_codec(codec), get_codec(target), text, port_rename_map={},
    )
    got, rest = READERS[target](job.rendered or "")
    if not got and not rest:
        assert (source, target) in IN_NO_LINE, job.rendered
        return
    assert (source, target) not in IN_NO_LINE
    other = LOW if primary == HIGH else HIGH
    assert got == [primary], job.rendered
    assert rest == ([] if target in ONE_ADDRESS else [other]), job.rendered


@pytest.mark.parametrize("target", sorted(SAYS_SECONDARY - {"fortigate_cli", "opnsense"}))
def test_no_committed_input_gives_an_interface_two_primary_addresses(target: str) -> None:
    """Every committed config with an interface of several addresses,
    onto each platform that has the word: one line without it a
    stanza."""
    asked = 0
    for codec, rel, path in CAPTURES:
        text = path.read_text(encoding="utf-8")
        tree = get_codec(codec).parse(text)
        if not any(len(r.ipv4_addresses) > 1 for r in (*tree.interfaces, *tree.vlans)):
            continue
        output = run_plan_with_checked_names(
            get_codec(codec), get_codec(target), text, port_rename_map={},
        ).rendered or ""
        asked += 1
        plain: list[str] = []
        for line in [*output.splitlines(), "end"]:
            if line and not line[0].isspace():
                assert len(plain) < 2, (rel, target, plain)
                plain = []
            elif re.match(r"\s+(?:ip|ipv4) address \d", line) and not line.endswith(" secondary"):
                plain.append(line.strip())
    assert asked >= 5


class TestJunos:
    """Junos has a word for the primary address and none for the others."""

    def _output(self, source: str) -> str:
        codec, _, text = SOURCES[source]
        return run_plan_with_checked_names(
            get_codec(codec), get_codec("juniper_junos"), text, port_rename_map={},
        ).rendered

    def test_primary_is_written_where_the_lowest_is_not_it(self) -> None:
        output = self._output("ios-xe")
        assert f"family inet address {HIGH}/24 primary" in output
        assert f"family inet address {LOW}/24 primary" not in output

    @pytest.mark.parametrize("source", ["junos", "junos, a VLAN"])
    def test_and_not_where_it_is(self, source: str) -> None:
        assert " primary" not in self._output(source)

    @pytest.mark.parametrize("source", ["junos, stated", "junos, a VLAN, stated"])
    def test_a_stated_one_is_written_back(self, source: str) -> None:
        assert self._output(source).count(f"address {HIGH}/24 primary") == 1

    @pytest.mark.parametrize("words", ["", " preferred", " vrrp-group 1 virtual-address 192.0.2.9"])
    def test_what_does_not_state_it(self, words: str) -> None:
        tree = get_codec("juniper_junos").parse(
            "set system host-name r1\n"
            f"set interfaces ge-0/0/1 unit 0 family inet address {LOW}/24\n"
            f"set interfaces ge-0/0/1 unit 0 family inet address {HIGH}/24{words}\n"
        )
        assert [(a.ip, a.is_secondary) for a in tree.interfaces[0].ipv4_addresses] == [
            (LOW, False), (HIGH, True),
        ]

    def test_the_lowest_is_by_number_and_not_by_spelling(self) -> None:
        tree = get_codec("juniper_junos").parse(
            "set system host-name r1\n"
            "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.100/25\n"
            "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.9/25\n"
        )
        assert [a.ip for a in tree.interfaces[0].ipv4_addresses] == ["192.0.2.9", "192.0.2.100"]


class TestTheTree:
    """The one way a tree says it (:func:`primary_address_first`)."""

    def _tree(self, *addresses: tuple[str, bool]) -> CanonicalIntent:
        held = [
            CanonicalIPv4Address(ip=ip, prefix_length=24, is_secondary=second)
            for ip, second in addresses
        ]
        return CanonicalIntent(
            interfaces=[CanonicalInterface(
                name="p1", ipv4_addresses=held,
                ipv6_addresses=[
                    CanonicalIPv6Address(ip=f"2001:db8:{n}::1", prefix_length=64) for n in (2, 1)
                ],
            )],
            vlans=[CanonicalVlan(id=10, ipv4_addresses=[a.model_copy() for a in held])],
        )

    def _held(self, tree: CanonicalIntent) -> list[tuple[str, bool]]:
        port, vlan = (
            [(a.ip, a.is_secondary) for a in record.ipv4_addresses]
            for record in (tree.interfaces[0], tree.vlans[0])
        )
        assert port == vlan
        return port

    def test_equals_are_marked_after_the_first(self) -> None:
        tree = self._tree((HIGH, False), (LOW, False), ("203.0.113.1", False))
        primary_address_first(tree, "vyos")
        assert self._held(tree) == [(HIGH, False), (LOW, True), ("203.0.113.1", True)]

    def test_the_mark_says_which_and_not_the_order(self) -> None:
        tree = self._tree((LOW, True), ("203.0.113.1", True), (HIGH, False))
        primary_address_first(tree, "cisco_nxos")
        assert self._held(tree) == [(HIGH, False), (LOW, True), ("203.0.113.1", True)]

    def test_two_with_no_word_on_a_platform_that_has_it_are_left(self) -> None:
        tree = self._tree((HIGH, False), (LOW, False))
        primary_address_first(tree, "cisco_nxos")
        assert self._held(tree) == [(HIGH, False), (LOW, False)]

    def test_an_address_that_is_no_number_is_after_the_numbers(self) -> None:
        tree = self._tree(("not.an.ip.address", False), ("1", False), (HIGH, False))
        primary_address_first(tree, "juniper_junos")
        assert self._held(tree)[0] == (HIGH, False)

    def test_more_digits_than_a_number_is_made_from_is_no_address(self) -> None:
        """``int`` refuses a text of some thousands of digits."""
        tree = self._tree((f"1.2.3.{'9' * 5000}", False), (HIGH, False))
        primary_address_first(tree, "juniper_junos")
        assert self._held(tree)[0] == (HIGH, False)

    def test_ipv6_addresses_are_equals(self) -> None:
        tree = self._tree((HIGH, False), (LOW, False))
        before = [a.model_dump() for a in tree.interfaces[0].ipv6_addresses]
        primary_address_first(tree, "juniper_junos")
        assert [a.model_dump() for a in tree.interfaces[0].ipv6_addresses] == before

    def test_what_is_no_tree_is_left_alone(self) -> None:
        primary_address_first({"interfaces": None}, "vyos")

    def test_who_has_a_word_for_it_is_what_the_parsers_mark(self) -> None:
        """What each parser itself marks, before the boundary does."""
        marks = set()
        for codec, _, text in SOURCES.values():
            raw = type(get_codec(codec)).parse.__wrapped__(get_codec(codec), text)
            if any(a.is_secondary for i in raw.interfaces for a in i.ipv4_addresses):
                marks.add(codec)
        assert marks - LOWEST_IS_PRIMARY == SAYS_SECONDARY - {"opnsense"}
