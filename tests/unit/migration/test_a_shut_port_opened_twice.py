"""An interface is up or shut by the word it states last.

A config can open the stanza of one interface more than once.  The device
applies each line to the one interface, so ``shutdown`` in the first stanza
holds after a second one that only describes the port.  Up to 0.9.0 five
parsers gave the second record the platform's default, and FortiOS's the
same for a second ``edit``: a renderer that writes the state of each record
wrote ``no shutdown`` after ``shutdown``, and the port was up, in a job
that said ``completed``.

The outputs are read as text, with each target's words typed here.
"""
from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

SHUT, UP, NEITHER = "shutdown", "no shutdown", "description y"

#: A port of each source, its address line, and the other interfaces of it
#: that are asked: a VLAN interface, a LAG, the management port.
SOURCES = {
    "arista_eos": ("Ethernet1", "ip address 192.0.2.1/24", ("Vlan10", "Port-Channel1")),
    "aruba_aoscx": ("1/1/1", "ip address 192.0.2.1/24", ("vlan 10", "lag 1", "mgmt")),
    "cisco_iosxe_cli": (
        "GigabitEthernet1/0/1", "ip address 192.0.2.1 255.255.255.0",
        ("Vlan10", "Port-channel 1", "Loopback1"),
    ),
    "cisco_iosxr": (
        "GigabitEthernet0/0/0/1", "ipv4 address 192.0.2.1 255.255.255.0",
        ("BVI10", "Bundle-Ether1", "MgmtEth0/RP0/CPU0/0"),
    ),
    "cisco_nxos": (
        "Ethernet1/1", "ip address 192.0.2.1/24", ("Vlan10", "port-channel 1", "mgmt0"),
    ),
    "dell_os10": (
        "ethernet1/1/1", "ip address 192.0.2.1/24", ("vlan10", "port-channel 1", "mgmt1/1/1"),
    ),
}

#: What each target writes for a port that is shut, and for one that is
#: up.  OPNsense has an element on an interface that is up and none on one
#: that is shut.
WORDS = {
    "arista_eos": (r" +shutdown", r" +no shutdown"),
    "aruba_aoscx": (r" +shutdown", r" +no shutdown"),
    "aruba_aoss": (r" +disable", r" +enable"),
    "cisco_iosxe": (r" *<enabled>false</enabled>", r" *<enabled>true</enabled>"),
    "cisco_iosxe_cli": (r" +shutdown", r" +no shutdown"),
    "cisco_iosxr": (r" +shutdown", r" +no shutdown"),
    "cisco_nxos": (r" +shutdown", r" +no shutdown"),
    "dell_os10": (r" +shutdown", r" +no shutdown"),
    "fortigate_cli": (r" +set status down", r" +set status up"),
    "juniper_junos": (r"set interfaces \S+ disable", r"delete interfaces \S+ disable"),
    "mikrotik_routeros": (r"set .*\bdisabled=yes\b.*", r"set .*\bdisabled=no\b.*"),
    "opnsense": (r"(?!)", r" *<enable/>"),
    "vyos": (r" +disable", r"(?!)"),
}

#: The ports a target has no name for: they are not in the output, and the
#: job is ``partial`` for it.
NO_NAME = {(source, "aruba_aoss") for source in ("aruba_aoscx", "cisco_nxos", "dell_os10")}


def _stanzas(name: str, *bodies: tuple[str, ...]) -> str:
    return "hostname s1\n!\n" + "".join(
        f"interface {name}\n" + "".join(f"  {line}\n" for line in body) + "!\n"
        for body in bodies
    )


def _states(source: str, name: str, *bodies: tuple[str, ...]) -> set[bool]:
    tree = get_codec(source).parse(_stanzas(name, *bodies))
    assert tree.interfaces
    return {iface.enabled for iface in tree.interfaces}


def _job(source: str, target: str, text: str) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


def _shut_and_up(target: str, output: str) -> tuple[int, int]:
    shut, up = (re.compile(word) for word in WORDS[target])
    lines = output.splitlines()
    return sum(bool(shut.fullmatch(x)) for x in lines), sum(bool(up.fullmatch(x)) for x in lines)


@pytest.mark.parametrize(("source", "name"), [
    (source, name)
    for source, (port, _address, others) in SOURCES.items() for name in (port, *others)
])
@pytest.mark.parametrize(("bodies", "up"), [
    (((SHUT,), (NEITHER,)), False),
    (((NEITHER,), (SHUT,)), False),
    (((SHUT,), (UP,)), True),
    (((UP,), (SHUT,)), False),
    (((UP,), (NEITHER,)), True),
    (((UP, SHUT), (NEITHER,)), False),
    (((SHUT, UP), (NEITHER,)), True),
    (((SHUT,), (UP,), (NEITHER,)), True),
    (((UP,), (SHUT,), (NEITHER,)), False),
    (((SHUT,), (NEITHER,), (UP,), (NEITHER,)), True),
])
def test_the_word_stated_last_is_every_records(source, name, bodies, up):
    assert _states(source, name, *bodies) == {up}


@pytest.mark.parametrize(("source", "name", "up"), [
    ("aruba_aoscx", "1/1/1", False),
    ("aruba_aoscx", "vlan 10", True),
    *[(source, SOURCES[source][0], True) for source in SOURCES if source != "aruba_aoscx"],
])
def test_an_interface_that_says_neither_keeps_the_platforms_default(source, name, up):
    assert _states(source, name, (NEITHER,), (NEITHER,)) == {up}


@pytest.mark.parametrize("source", SOURCES)
def test_one_port_says_nothing_for_another(source):
    port = SOURCES[source][0]
    other = port[:-1] + "2"
    tree = get_codec(source).parse(
        _stanzas(port, (SHUT,)) + _stanzas(other, (UP,)) + _stanzas(port, (NEITHER,))
    )
    assert {(i.name, i.enabled) for i in tree.interfaces} == {(port, False), (other, True)}


@pytest.mark.parametrize("source", ["cisco_iosxe_cli", "cisco_nxos"])
def test_the_name_in_another_letter_case_is_the_same_port(source):
    port = SOURCES[source][0]
    tree = get_codec(source).parse(
        _stanzas(port, (SHUT,)) + _stanzas(port.lower(), (NEITHER,))
    )
    assert {iface.enabled for iface in tree.interfaces} == {False}


@pytest.mark.parametrize(("source", "short"), [
    ("cisco_iosxe_cli", "Gi1/0/1"), ("cisco_nxos", "Eth1/1"), ("cisco_iosxr", "Gi0/0/0/1"),
])
def test_a_short_form_of_the_name_is_another_interface(source, short):
    """A device prints the name in full.  These parsers keep a typed short
    form as a name of its own, for its state as for everything else."""
    port = SOURCES[source][0]
    tree = get_codec(source).parse(_stanzas(port, (SHUT,)) + _stanzas(short, (NEITHER,)))
    assert [(i.name, i.enabled) for i in tree.interfaces] == [(port, False), (short, True)]


@pytest.mark.parametrize(("parent", "unit"), [
    ((SHUT,), (UP,)), ((UP,), (SHUT,)), ((SHUT,), (NEITHER,)), ((NEITHER,), (SHUT,)),
])
@pytest.mark.parametrize("unit_first", [False, True])
def test_a_sub_interface_and_its_port_each_have_their_own(parent, unit, unit_first):
    port = SOURCES["cisco_iosxr"][0]
    stanzas = [_stanzas(port, parent), _stanzas(f"{port}.10", ("encapsulation dot1q 10", *unit))]
    tree = get_codec("cisco_iosxr").parse("".join(stanzas[::-1] if unit_first else stanzas))
    assert {i.name: i.enabled for i in tree.interfaces} == {
        port: SHUT not in parent, f"{port}.10": SHUT not in unit,
    }


@pytest.mark.parametrize("target", sorted(list_public_codecs()))
@pytest.mark.parametrize("source", SOURCES)
def test_a_shut_port_is_shut_in_the_output(source, target):
    port, address, _others = SOURCES[source]
    first = ("no switchport", address) if source not in ("aruba_aoscx", "cisco_iosxr") else (address,)
    job = _job(source, target, _stanzas(port, (*first, SHUT), (NEITHER,)))
    assert job.rendered
    if (source, target) in NO_NAME:
        assert job.status.value == "partial"
        assert "192.0.2.1" not in job.rendered
        return
    assert "192.0.2.1" in job.rendered
    shut, up = _shut_and_up(target, job.rendered)
    assert up == 0
    assert shut >= 1 or target == "opnsense"


@pytest.mark.parametrize("target", sorted(set(list_public_codecs()) - {"aruba_aoss"}))
def test_an_aos_cx_port_that_is_up_stays_up(target):
    """The other way round: an AOS-CX port is down until it says ``no
    shutdown``, so its second record was shut."""
    port, address, _others = SOURCES["aruba_aoscx"]
    job = _job("aruba_aoscx", target, _stanzas(port, (address, UP), (NEITHER,)))
    assert "192.0.2.1" in job.rendered
    assert _shut_and_up(target, job.rendered)[0] == 0


@pytest.mark.parametrize("between", ["", "end\nconfig system interface\n"])
@pytest.mark.parametrize(("first", "second", "up"), [
    ("set status down", "set alias x", False),
    ("set alias x", "set status down", False),
    ("set status down", "set status up", True),
    ("set status up", "set status down", False),
    ("set status up", "set alias x", True),
])
def test_a_fortios_port_that_is_edited_again(first, second, up, between):
    text = (
        f'config system interface\n    edit "port1"\n        {first}\n    next\n{between}'
        f'    edit "port1"\n        {second}\n    next\n'
        f'    edit "PORT1"\n        set status {"down" if up else "up"}\n    next\n'
        '    edit "port2"\n        set alias z\n    next\nend\n'
    )
    tree = get_codec("fortigate_cli").parse(text)
    assert {i.enabled for i in tree.interfaces if i.name == "port1"} == {up}
    # A name in another letter case is another interface on FortiOS.
    assert [i.enabled for i in tree.interfaces if i.name == "PORT1"] == [not up]
    assert [i.enabled for i in tree.interfaces if i.name == "port2"] == [True]


def test_the_words_of_the_targets_are_words_they_write():
    """A reader that knows no word of a target finds nothing wrong."""
    port, address, _others = SOURCES["cisco_iosxe_cli"]
    for target in sorted(list_public_codecs()):
        job = _job("cisco_iosxe_cli", target, _stanzas(port, ("no switchport", address, SHUT)))
        assert target == "opnsense" or _shut_and_up(target, job.rendered)[0] == 1, target
    for target in ("aruba_aoscx", "cisco_iosxe", "cisco_nxos", "dell_os10", "mikrotik_routeros",
                   "opnsense"):
        job = _job("cisco_iosxe_cli", target, _stanzas(port, ("no switchport", address, UP)))
        assert _shut_and_up(target, job.rendered)[1] == 1, target
