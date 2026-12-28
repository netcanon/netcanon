"""A Junos port whose unit 0 has ``family inet`` or ``inet6`` and no
address is routed: it is in no VLAN, and the output says so.

Up to 0.8.2 it came out as a port with no line of its own for it, which
a switch has in its default VLAN, in a job that said nothing.  What the
targets write for such a port has its tests in
``tests/unit/migration/test_a_port_in_no_vlan.py``; here is which Junos
port is one, and that the line reaches the output.

A port that borrows its address (``unnumbered-address``) is one as well.
Up to 0.9.0 it was not, and the test said so: the port is routed, its
address is not in the output, and without the note it came out as a
switch port on the target.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.codecs.test_xml_text import INPUTS

_PORT = "set interfaces ge-0/0/1 "
_INET = f"{_PORT}unit 0 family inet\n"
_WITH_LINE = ("arista_eos", "cisco_nxos", "dell_os10")


def _noted(text: str) -> list[str]:
    tree = get_codec("juniper_junos").parse(f"set system host-name r1\n{text}")
    assert tree.interfaces, "no interface was read"
    return [iface.name for iface in tree.interfaces if iface._no_switchport]


def _job(target: str, text: str):
    return run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec(target),
        f"set system host-name r1\n{text}", port_rename_map={},
    )


@pytest.mark.parametrize(("text", "name"), [
    (_INET, "ge-0/0/1"),
    (f"{_PORT}unit 0 family inet6\n", "ge-0/0/1"),
    (f"{_PORT}unit 0 family inet mtu 1400\n", "ge-0/0/1"),
    # Its address is another interface's, or one the device makes.
    (f"{_PORT}unit 0 family inet unnumbered-address lo0.0\n", "ge-0/0/1"),
    (f"{_PORT}unit 0 family inet6 address 2001:db8::/64 eui-64\n", "ge-0/0/1"),
    (f"{_PORT}unit 0 family inet filter input IN\n", "ge-0/0/1"),
    ("set interfaces ae1 unit 0 family inet\n", "ae1"),
    ("set interfaces reth0 unit 0 family inet\n", "reth0"),
    ("set interfaces xe-0/0/6:2 unit 0 family inet\n", "xe-0/0/6:2"),
    (f"set groups G interfaces ge-0/0/1 unit 0 family inet\nset apply-groups G\n{_PORT}description a\n", "ge-0/0/1"),
])
def test_a_routed_port_with_no_address(text: str, name: str) -> None:
    assert _noted(text) == [name]


def test_the_form_with_braces() -> None:
    text = "interfaces {\n    ge-0/0/1 {\n        unit 0 {\n            family inet;\n        }\n    }\n}\n"
    tree = get_codec("juniper_junos").parse(text)
    assert [(i.name, i._no_switchport) for i in tree.interfaces] == [("ge-0/0/1", True)]


@pytest.mark.parametrize("text", [
    f"{_PORT}description a\n",
    f"{_PORT}unit 0 family inet address 192.0.2.1/24\n",
    f"{_PORT}unit 0 family inet6 address 2001:db8::1/64\n",
    f"{_INET}{_PORT}unit 0 family inet6 address 2001:db8::1/64\n",
    f"{_PORT}unit 0 family inet dhcp\n",
    f"{_PORT}unit 0 family inet6 dhcpv6-client client-type stateful\n",
    f"{_PORT}unit 0 family ethernet-switching vlan members 10\nset vlans v vlan-id 10\n",
    f"{_INET}{_PORT}unit 0 family ethernet-switching interface-mode trunk\n",
    f"{_INET}{_PORT}ether-options 802.3ad ae1\n",
    f"{_PORT}unit 5 vlan-id 5\n{_PORT}unit 5 family inet\n",
    f"{_PORT}vlan-tagging\n{_PORT}unit 0 vlan-id 7\n{_INET}",
    f"{_INET}{_PORT}description a\ndeactivate interfaces ge-0/0/1 unit 0\n",
    *(f"set interfaces {name} unit 0 family inet\n" for name in (
        "irb", "lo0", "st0", "fxp0", "em0", "me0", "vme",
        # Tunnels and service interfaces, some named as a port is.
        "lt-0/0/0", "gr-0/0/0", "vt-0/0/0", "ip-0/0/0", "gr-0/0/0:1", "pp0", "fti0", "ps0",
    )),
])
def test_what_is_not_one(text: str) -> None:
    assert _noted(text) == []


@pytest.mark.parametrize("target", _WITH_LINE)
def test_the_output_has_the_line(target: str) -> None:
    job = _job(target, _INET)
    assert re.findall(r"^ +no switchport$", job.rendered, re.M) != []
    assert "no switchport" not in _job(target, f"{_PORT}description a\n").rendered


@pytest.mark.parametrize(("name", "onto"), [
    ("reth0", "Port-Channel7"), ("ae0", "Port-Channel7"),
    ("xe-0/0/6:2", "Ethernet7"), ("ge-0/0/6", "Ethernet7"),
])
def test_a_port_the_operator_names_keeps_the_line(name: str, onto: str) -> None:
    """The classifier reads neither ``reth0`` nor ``xe-0/0/6:2``: the
    map settles the name, and the job has nothing left to say of it."""
    job = run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec("arista_eos"),
        f"set system host-name r1\nset interfaces {name} unit 0 family inet\n",
        port_rename_map={name: onto},
    )
    stanza = job.rendered.split(f"interface {onto}\n", 1)[1].split("!", 1)[0]
    assert "no switchport" in [line.strip() for line in stanza.splitlines()]


@pytest.mark.parametrize("target", _WITH_LINE)
def test_a_shut_port_stays_shut(target: str) -> None:
    lines = [line.strip() for line in _job(target, f"{_PORT}disable\n{_INET}").rendered.splitlines()]
    assert "no switchport" in lines
    assert "shutdown" in lines
    assert "no shutdown" not in lines


def test_aos_s_says_it_and_holds_the_job() -> None:
    job = _job("aruba_aoss", _INET)
    said = [line for line in job.rendered.splitlines() if "; review:" in line]
    assert len(said) == 1
    assert "this port is routed, in no VLAN" in said[0]
    assert "no switchport" not in said[0], "Junos has no such line"
    assert job.status.value == "partial"


def test_a_shut_port_holds_no_job_on_aos_s() -> None:
    job = _job("aruba_aoss", f"{_PORT}disable\n{_INET}")
    assert "   disable" in job.rendered.splitlines()
    assert "; the source has this port in no VLAN" in job.rendered
    assert job.status.value == "completed"


def test_the_committed_inputs() -> None:
    """Each port the text states so, by a reader of its own, and none
    besides.  It reads the set form alone, a unit 0 line at a time."""
    asked = found = 0
    for codec, path in INPUTS:
        text = path.read_text(encoding="utf-8", errors="replace")
        if not codec.startswith("juniper_junos") or not re.search(r"^set interfaces ", text, re.M):
            continue
        asked += 1
        units: dict[str, list[str]] = {}
        for name, rest in re.findall(r"^set interfaces ((?:ge|xe|et|ae)-?[\d/]+) unit 0 (.+?)\s*$", text, re.M):
            units.setdefault(name, []).append(rest)
        expected = {
            name for name, lines in units.items()
            if any(re.match(r"family inet6?\b", line) for line in lines)
            and not any(re.search(r"address|dhcp|ethernet-switching|vlan-id|vlan-tags", line) for line in lines)
        }
        tree = get_codec("juniper_junos").parse(text)
        noted = {i.name for i in tree.interfaces if i._no_switchport}
        assert noted == expected, path.name
        found += len(noted)
    assert asked >= 5
    assert found == 24
