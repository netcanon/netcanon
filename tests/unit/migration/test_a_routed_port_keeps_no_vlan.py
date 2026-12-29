"""A port that says ``no switchport`` is in no VLAN, whatever switchport
lines are left on it.

Up to 0.9.0 the leftover lines won from IOS-XE, NX-OS, EOS and OS10: the
port was a switched one, a member of the VLAN, and on Junos ``vlan
members`` in a job that said ``completed``.  Each case is asked of the
tree, of every VLAN's own member list and of the text of the output.
"""
from __future__ import annotations

from typing import NamedTuple

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names


class _Source(NamedTuple):
    port: str
    lag: str
    member: str
    address: str
    vrf: str


_SOURCES = {
    "cisco_iosxe_cli": _Source(
        "GigabitEthernet1/0/5", "Port-channel1", " channel-group 1 mode active\n",
        " ip address 192.0.2.1 255.255.255.0\n", " vrf forwarding BLUE\n"),
    "cisco_nxos": _Source(
        "Ethernet1/5", "port-channel1", " channel-group 1 mode active\n",
        " ip address 192.0.2.1/24\n", " vrf member BLUE\n"),
    "arista_eos": _Source(
        "Ethernet5", "Port-Channel1", " channel-group 1 mode active\n",
        " ip address 192.0.2.1/24\n", " vrf BLUE\n"),
    "dell_os10": _Source(
        "ethernet1/1/5", "port-channel1", " channel-group 1 mode active\n",
        " ip address 192.0.2.1/24\n", " ip vrf forwarding BLUE\n"),
}
_NO = " no switchport\n"
_ACCESS = " switchport access vlan 20\n"
_MODE = " switchport mode access\n"
_TRUNK = " switchport mode trunk\n switchport trunk allowed vlan 20\n"
_LEFTOVERS = {
    "access": _ACCESS,
    "mode": _MODE,
    "mode and access": _MODE + _ACCESS,
    "trunk": _TRUNK,
    "trunk of every VLAN": " switchport mode trunk\n",
    "trunk lines and no mode": " switchport trunk allowed vlan 20\n",
}

_every_source = pytest.mark.parametrize("source", list(_SOURCES))


def _text(name: str, *stanzas: str) -> str:
    # OS10 declares a VLAN by its interface.
    vlan = "interface vlan20" if name.startswith("ethernet") else "vlan 20"
    return f"hostname sw\n!\n{vlan}\n!\n" + "".join(
        f"interface {name}\n{lines}!\n" for lines in stanzas
    )


def _records(source: str, text: str, name: str):
    tree = get_codec(source).parse(text)
    return tree, [iface for iface in tree.interfaces if iface.name.lower() == name.lower()]


def _state(iface) -> tuple:
    return (
        iface.switchport_mode, iface.access_vlan, iface.trunk_native_vlan,
        iface.trunk_allowed_vlans, iface.voice_vlan,
    )


def _in_a_vlan(tree, name: str) -> list[int]:
    return [
        vlan.id for vlan in tree.vlans
        if name.lower() in (port.lower() for port in (*vlan.tagged_ports, *vlan.untagged_ports))
    ]


def _rows(tree) -> list[str]:
    return [row for row in tree.dropped_tier3_sections if "`no switchport`" in row]


def _is_routed(source: str, text: str, name: str, said: int = 1) -> None:
    tree, records = _records(source, text, name)
    assert records
    for iface in records:
        assert _state(iface) == (None, None, None, [], None)
        assert iface._no_switchport
    assert _in_a_vlan(tree, name) == []
    assert len(_rows(tree)) == said, tree.dropped_tier3_sections


def _onto(source: str, target: str, text: str):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


@_every_source
@pytest.mark.parametrize("kept", list(_LEFTOVERS))
@pytest.mark.parametrize("address", [True, False])
def test_the_lines_left_on_a_routed_port_put_it_in_no_vlan(
    source: str, kept: str, address: bool,
) -> None:
    form, lines = _SOURCES[source], _LEFTOVERS[kept]
    with_address = form.address if address else ""
    for stanza in (_NO + lines, lines + _NO):
        text = _text(form.port, stanza + with_address)
        _is_routed(source, text, form.port)


@_every_source
@pytest.mark.parametrize("kept", ["access", "mode and access", "trunk"])
def test_no_output_puts_the_port_in_the_vlan(source: str, kept: str) -> None:
    """Junos names the VLAN on the port, AOS-S the port on the VLAN."""
    form = _SOURCES[source]
    text = _text(form.port, _LEFTOVERS[kept] + _NO + form.address)
    junos = _onto(source, "juniper_junos", text)
    assert "192.0.2.1/24" in junos.rendered
    assert "members" not in junos.rendered and "ethernet-switching" not in junos.rendered
    assert junos.status.value == "completed", junos.warnings
    assert [row for row in junos.dropped_tier3_sections if "`no switchport`" in row]

    aoss = _onto(source, "aruba_aoss", text).rendered
    lines = [line.strip() for line in aoss.splitlines()]
    after = lines[lines.index("vlan 20"):]
    assert not [
        line for line in after[:after.index("exit")] if line.startswith(("tagged", "untagged"))
    ], aoss


@_every_source
@pytest.mark.parametrize("target", ["cisco_iosxe_cli", "cisco_nxos", "arista_eos", "dell_os10"])
def test_the_port_is_written_as_a_routed_one(source: str, target: str) -> None:
    form = _SOURCES[source]
    for lines in (_ACCESS, _TRUNK):
        out = _onto(source, target, _text(form.port, lines + _NO + form.address)).rendered
        assert "192.0.2.1" in out
        assert "switchport access vlan 20" not in out and "allowed vlan" not in out, out
        assert "switchport mode" not in out, out


@_every_source
def test_a_bare_switchport_after_it_makes_the_port_switched_with_its_lines(source: str) -> None:
    """The lines count again.  That a device keeps them over the two
    lines is an inference: no vendor's page read for this says so."""
    form = _SOURCES[source]
    for stanza in (
        _NO + " switchport\n" + _MODE + _ACCESS,
        _MODE + _ACCESS + _NO + " switchport\n",
        _MODE + _NO + _ACCESS + " switchport\n",
    ):
        tree, (iface,) = _records(source, _text(form.port, stanza), form.port)
        assert (iface.switchport_mode, iface.access_vlan) == ("access", 20)
        assert _in_a_vlan(tree, form.port) == [20]
        assert not iface._no_switchport and not _rows(tree)


@_every_source
def test_the_port_is_asked_and_not_the_stanza(source: str) -> None:
    form = _SOURCES[source]
    for stanzas in (
        (_NO + _ACCESS + form.vrf + form.address, " description d\n"),
        (_NO + _ACCESS + form.address, form.vrf),
        (_NO + form.address, _MODE + _ACCESS),
        (_TRUNK, _NO + form.address),
        (_ACCESS, form.address, _NO),
    ):
        text = _text(form.port, *stanzas)
        _is_routed(source, text, form.port)
        for target in ("arista_eos", "cisco_nxos", "dell_os10", "juniper_junos"):
            out = _onto(source, target, text).rendered
            assert "192.0.2.1" in out
            assert "access vlan 20" not in out and "members" not in out, out
            assert "allowed vlan" not in out and "switchport mode" not in out, out


@_every_source
def test_a_switched_port_with_a_later_address_is_as_it_was(source: str) -> None:
    """No line says that it is routed."""
    form = _SOURCES[source]
    tree, records = _records(source, _text(form.port, _MODE + _ACCESS, form.address), form.port)
    assert (records[0].switchport_mode, records[0].access_vlan) == ("access", 20)
    assert _in_a_vlan(tree, form.port) == [20]
    assert not [iface for iface in records if iface._no_switchport] and not _rows(tree)


@_every_source
def test_a_routed_port_channel_is_a_port_like_any_other(source: str) -> None:
    form = _SOURCES[source]
    _is_routed(source, _text(form.lag, _ACCESS + _NO + form.address), form.lag)
    _is_routed(source, _text(form.lag, _TRUNK + _NO + form.address), form.lag)


@_every_source
def test_a_member_of_a_port_channel_keeps_its_lines(source: str) -> None:
    """OS10 prints ``no switchport`` on every member, so the line does
    not say there that the port is routed."""
    form = _SOURCES[source]
    tree, (iface,) = _records(source, _text(form.port, _NO + form.member + _MODE + _ACCESS), form.port)
    assert (iface.switchport_mode, iface.access_vlan) == ("access", 20)
    assert not iface._no_switchport and not _rows(tree)


def test_a_voice_vlan_goes_with_the_others() -> None:
    form = _SOURCES["cisco_iosxe_cli"]
    voice = " switchport voice vlan 30\n"
    _is_routed("cisco_iosxe_cli", _text(form.port, voice + _NO + form.address), form.port)
    _is_routed("cisco_iosxe_cli", _text(form.port, _ACCESS + voice + _NO), form.port)
    _tree, (iface,) = _records("cisco_iosxe_cli", _text(form.port, _ACCESS + voice), form.port)
    assert iface.voice_vlan == 30


@_every_source
def test_a_routed_port_with_no_such_line_is_not_said(source: str) -> None:
    form = _SOURCES[source]
    _is_routed(source, _text(form.port, _NO + form.address), form.port, said=0)


@_every_source
def test_there_is_one_row_a_port_and_a_bound_on_the_rows(source: str) -> None:
    form = _SOURCES[source]
    tree, _records_of_it = _records(
        source, _text(form.port, _NO + _MODE + _ACCESS + _TRUNK, _ACCESS), form.port,
    )
    (row,) = _rows(tree)
    assert form.port.lower() in row.lower() and "20" not in row

    many = "hostname sw\n!\n" + "".join(
        f"interface {form.lag[:-1]}{number}\n{_ACCESS}{_NO}!\n" for number in range(1, 251)
    )
    rows = [
        row for row in get_codec(source).parse(many).dropped_tier3_sections
        if row.startswith("disabled: ")
    ]
    assert len(rows) == 201 and "50 more" in rows[-1]


@pytest.mark.parametrize("source", ["cisco_iosxe_cli", "cisco_nxos"])
def test_a_mode_the_tree_does_not_hold_is_not_said_of_a_routed_port(source: str) -> None:
    form = _SOURCES[source]
    lines = " switchport mode private-vlan host\n"
    tree, _ = _records(source, _text(form.port, lines), form.port)
    assert [row for row in tree.dropped_tier3_sections if row.startswith("switchport mode")]
    text = _text(form.port, lines + _NO + form.address)
    _is_routed(source, text, form.port)
    tree, _ = _records(source, text, form.port)
    assert not [row for row in tree.dropped_tier3_sections if row.startswith("switchport mode")]
    # A switched port in such a mode beside it is still said, and both are.
    other = form.port[:-1] + "6"
    rows = get_codec(source).parse(text + f"interface {other}\n{lines}!\n").dropped_tier3_sections
    (mode,) = [row for row in rows if row.startswith("switchport mode")]
    assert other.lower() in mode.lower() and form.port.lower() not in mode.lower()
    assert len([row for row in rows if "`no switchport`" in row]) == 1


@pytest.mark.parametrize("source", [name for name in _SOURCES if name != "dell_os10"])
def test_a_native_vlan_goes_with_the_others(source: str) -> None:
    """On OS10 a trunk's native VLAN is its access line."""
    form = _SOURCES[source]
    native = " switchport trunk native vlan 20\n"
    _is_routed(source, _text(form.port, native + _NO + form.address), form.port)
    _is_routed(source, _text(form.port, _NO + _TRUNK + native), form.port)


def test_an_os10_trunks_access_line_goes_with_the_others() -> None:
    form = _SOURCES["dell_os10"]
    _is_routed("dell_os10", _text(form.port, _TRUNK + _ACCESS + _NO), form.port)
